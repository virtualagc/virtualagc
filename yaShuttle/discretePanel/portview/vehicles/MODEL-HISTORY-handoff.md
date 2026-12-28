# Vehicle models back in time: ISS, Mir, Hubble (handoff for a modelling agent)

Written 2026-12-28 for an AI agent (Claude or Codex) that will work in a SEPARATE COPY of the portview models, not in the live
tree.  Nothing here is imported into the simulator until the owner says so.

## 1. The problem

portview draws each rendezvous target as it looked at the END of the Shuttle era, but the missions the simulator flies span 1981-2011:

| Mission in the simulator | Target | Date of the encounter | What portview draws now | Wrong by |
|---|---|---|---|---|
| STS-134 | ISS | May 2011 | `iss` = the STS-134 station (NASA IGOAL model, minus STS-134's own cargo) | nothing (this is the reference) |
| STS-117 (OI-30, a flightwizard mission) | ISS | June 2007 | the same 2011 station | everything added after mid-2007 (see 4.1) |
| STS-81 (Mir, flightwizard mission) | Mir | January 1997 | `mir` = Mir as at STS-91, June 1998 | visitors; Spektr was still undamaged (damaged 25 June 1997) (see 4.2) |
| STS-103 (phase 3, NOT started) | Hubble | December 1999 | `hst` = after SM4 (2009); `hst1990` = as deployed | the SM3A-era configuration (see 4.3) |

The owner's idea: start from the existing "young" models and work BACKWARD, mostly by SUBTRACTING components that were added later, and by
REPAIRING (non-subtractive) the damage the later models carry that did not yet exist at the earlier date.  Open questions for the owner are in section 8;
ask before assuming.

## 2. Where the models are

* Code and recipes are in the repo, `yaShuttle/discretePanel/portview/`:
  * `fetch_assets.py` -- downloads and prepares the ISS: NASA 3D Resources "ISS (D) (IGOAL)" (`.glb`, Draco-compressed; needs DracoPy and pygltflib), plus
    Pirs and the visiting vehicles from "ISS (C) (High Res)", the S1 radiator's peeled face sheet (`prepare_iss_radiator_damage`, line ~1445), the PMA-2
    centreline target (`prepare_iss_cl_target`).  `prepare_iss(keep)` line ~652; `prepare_iss_visitors` line ~1205.
  * `vehicles/KEY.py` -- every other vehicle is BUILT IN CODE (Mir: `mir.py` + `_mir_core.py`, `_mir_shapes.py`, `_mir_soyuz.py`, `_mir_tks.py`; Hubble: `hst.py`,
    `hst1990.py`, `_hst_model.py`, `_hst_geom.py`, `_hst_tex.py`).  `vehicles/__init__.py` documents the contract: a module defines `KEY` and `build(kit)` returning
    `dict(meta=dict(name, frame, source, norad, mag_1000km, ...), parts=[...])`, parts in the vehicle's body frame, METRES, origin at the CENTRE OF MASS.
    `vehicles/SURVEY.md` surveys every object the Shuttle met.
* The BUILT models (not in git; `.gitignore` has `cache/`) are `portview/cache/models/KEY/`: `model.json`, `model.npz` (per part: pos, nrm, uv, ...) and
  `texN.jpg`.  Sizes: `iss` 37 MB (1,977,295 triangles, 33 textures), `mir` 1.6 MB, `hst` 1.3 MB, `hst1990` 1.1 MB.  `python3 portview/fetch_assets.py
  --vehicles KEY --rebuild` rebuilds one from its module.  Shipped to other machines inside `portview-essential.7z` / `portview-optional.7z`.
* How a model is chosen: `portview.py` hard-wires `cache/models/iss` for the ISS (`ISS_MODEL`, line ~308); every other prepared model whose `model.json` has a NORAD
  id is drawn when the target's NORAD id matches (`vehicle_models()`, line ~310); a model whose `model.json` has `variant_of: NORAD` instead of `norad` is a VARIANT
  of that vehicle and is drawn only when named with `portview.py --vehicle KEY` (this is how `hst1990` works).  There is no variant mechanism for the ISS yet:
  that, and the wizard's choice of model per mission, are INTEGRATION steps for later (section 7), not for the modelling agent.
* Reference for the Mir frame and the STS-81 docking geometry: `yaShuttle/yaGPC2/HANDOFF-MIR-STS81.md` (the Docking Module's free APAS face at (2.929, 0.081, 17.698) m,
  axis +Z, body frame +X forward, +Y toward Spektr, +Z nadir when docked from below).  ISS frame: analysis frame, +X forward, +Y starboard, +Z nadir, origin near S0.

## 3. Rules

* WORK ON A COPY.  Copy `portview/cache/models/{iss,mir,hst,hst1990}` and `portview/vehicles/` to a scratch directory (or a git worktree plus a copy of `cache/models`).
  Never edit `cache/models/*` or the `vehicles/*.py` of the live tree.  Name every new model with a NEW key (suggested below) so it can never be mistaken for the original.
* Free sources only.  NASA 3D Resources models are public domain; keep a `source` string in `model.json` naming every input (as the existing ones do).  No flight software,
  no proprietary CAD, nothing scraped from sites with unclear licences.  Photograph/drawing references may guide dimensions, but do not copy copyrighted imagery into textures.
* Frames and units must not change: metres, the vehicle's own frame, origin at the centre of mass (shifting the origin when mass is removed is part of the job: recompute the
  centre of mass from the module masses as the existing code does, e.g. `mir.py`'s `com_node_frame`, and record it).
* A subtraction must leave a CLOSED, plausible hull: removing a module exposes its berthing port / the face it covered (a PMA, a CBM ring, a truss end cap), not a hole.
* Docking-critical geometry must not move: the ISS PMA-2 APAS face and the centreline target (`cl_target` in `model.json`: [15.655, 0.0, 5.562]); Mir's Docking Module face.  The
  simulator docks to these numbers; the owner's rendezvous results depend on them.
* Keep the triangle budget in view: the ISS is already 2 M triangles; removals should REDUCE it.  Test in portview (section 6) on the owner's class of GPU.
* Record every removal/addition in a per-model CHANGELOG (part name, reason, source, date of the real event) so a later reader can audit the history.

## 4. What each target needs (the chronology is from memory: VERIFY every date and position against the cited NASA/ESA/RSA sources before cutting)

### 4.1 ISS: STS-134 (May 2011) back to STS-117 (June 2007)
Two states matter for STS-117, because it delivered the S3/S4 truss segment (assembly flight 13A):
(a) at rendezvous and docking: BEFORE S3/S4 and its arrays; (b) at undocking: S3/S4 installed, the 2A and 4A arrays deployed, the P6 array in its then retracted/partly retracted state.
The station in June 2007, to be confirmed: Zarya, Unity (Node 1), Zvezda, Destiny, Quest, Pirs, Z1 truss with P6 mounted on it (P6 was moved to the end of the P5 in October 2007,
STS-120), S0, P1, S1, P3/P4 with the 2B and 4B... (check which arrays), P5, Canadarm2 on the Mobile Transporter.  Later additions to remove, with their dates (verify): Harmony/Node 2
(STS-120, Oct 2007), Columbus (STS-122, Feb 2008), Kibo ELM-PS and JEM (STS-123/124/127, 2008-09), Dextre (STS-123), Poisk (Nov 2009), ELC-1/-2 (STS-129, Nov 2009),
Tranquility and the Cupola (STS-130, Feb 2010), Rassvet (STS-132, May 2010), PMM Leonardo and ELC-4 (STS-133, Feb 2011), the P6 relocation, S5/S6 etc.  Also visiting vehicles:
the model carries Progress M-10M, Soyuz TMA-20 and TMA-21, ATV-2 (`visitors` in `model.json`); 2007 had Soyuz TMA-10 and Progress M-60/M-61 (check docking ports and the dates).
REPAIR (non-subtractive): `radiator_damage: true` -- the model's S1 radiator has the peeled face sheet seen in 2011; confirm when that damage appeared and repair it for earlier dates if it
post-dates them.  Check the other damage in the model (e.g. torn array blankets, missing panels) against the date.

### 4.2 Mir: STS-91 (June 1998) back to STS-81 (January 1997)
The layout was unchanged from April 1996 (Priroda) to the end, so for STS-81 almost nothing is subtracted: Core, Kvant-1, Kvant-2, Kristall + Docking Module (the Shuttle's port), Spektr,
Priroda.  The work is (a) VISITORS: STS-81 saw Soyuz TM-25 (docked since Feb 1997? check) and a Progress (check), where the model has Soyuz TM-27 and Progress M-39; (b) REPAIR:
Spektr was struck by Progress M-34 on 25 June 1997 (after STS-81): restore its solar array and hull in the January 1997 model; check the model's current state of Spektr and of the Kvant-1
cooperative array; (c) anything the STS-91-era model shows that the Jan 1997 Mir did not have (check solar-array additions, the Sofora girder extension, antennas, thermal blankets).
Other Mir missions the owner may want later (not in the simulator yet): STS-71 (June 1995: Kristall already docked; the Docking Module NOT yet -- it came with STS-74, Nov 1995),
STS-74, 76, 79, 84, 86 (Sept 1997: Spektr already damaged), 89, 91.

### 4.3 Hubble: STS-103 (December 1999) -- phase 3, not started
`hst` is the post-SM4 (2009) telescope with the rigid SA3 arrays and the NOBL covers and soft capture mechanism; `hst1990` is as deployed (flexible SA1 arrays, no NOBL, no SCM).  The December 1999
state (after SM1 1993, SM2 1997, before SM3B 2002 and SM4 2009) needs: the SA2 arrays (check what flew when), the COSTAR/WFPC2 era instruments, which NOBL covers/MLI were present
after SM3A's repairs (SM3A itself is the mission), no SCM.  `_hst_model.build(kit, '1990' | '2009', ...)` is parameterised by year: the likely route is a third year, '1999'.  Verify every item
against the HST SM3A media reference guide.

## 5. Suggested keys and deliverables

* ISS: `iss2007a` (docking state, before S3/S4), `iss2007b` (undock state, after).  Mir: `mir1997`.  Hubble: `hst1999`.  (Change names if the owner prefers.)
* For each: the built `cache/models/KEY/` directory (same layout as the originals, `model.json` carries `norad` (the vehicle's own id) OR `variant_of` -- use `variant_of` so it cannot
  displace the original), the generating script or `vehicles/KEY.py`, and `KEY-CHANGELOG.md`.
* For the ISS (no variant mechanism, a prepared model rather than code): a script in the style of `prepare_iss` that starts from the prepared `iss` model, removes named parts and writes
  `iss2007a`.  Do NOT rebuild from the original glb unless a part cannot be isolated in the prepared model; name the parts you removed by their `model.npz` part names (the materials and
  part names are in `model.json`).

## 6. How to check your work

* `python3 discretePanel/portview.py --test vbar --test-target KEY` or `--test flyaround` shows a model on its own; run it on the owner's kind of display (`DISPLAY=:77` under Xvfb works for
  stills, but title bars and GPU behaviour differ).  Compare against the cited photographs by eye at a few ranges and aspects; the existing models were checked this way
  (see `mir.py`'s docstring and `HANDOFF-MIR-STS81.md`).
* The owner will fly the simulator with it (rendezvous scenarios) and judge: do not claim "matches" on your own.

## 7. After the owner accepts a model (NOT the modelling agent's job)

* Add a model-per-mission choice to the wizard (e.g. an `extras`/env entry the way `FLY_*` variables are set) and a `variant_of` path for the ISS in `portview.py` (`ISS_MODEL` is
  hard-wired today).
* `pack_archives.py` to include the new `cache/models/KEY/` directories in the optional archive; the owner uploads (ibiblio uploads are currently broken: peers get files from the dropbox,
  `/mnt/STORAGE/forClaude`).
* Run the mission's gate on every platform (Linux, Mac, Win11, WSL, Pi) -- the models are plain data, but triangle counts matter on the Pi.

## 8. The owner's answers (2026-12-28) and what follows from them

1. DAMAGE.  Only REAL-WORLD damage is meant: the S1 radiator and Spektr.  If research finds other real damage on these vehicles (or on Hubble) that the later model shows and the
   earlier date did not have, repair it in the appropriate-age model too.  Mesh quality is not the concern for the ISS (its mesh is very good).  The Mir mesh is good but less so:
   IMPROVING THE MIR MODEL is welcome as an extra, after the history work, and only on a new key (never over `mir`).
2. SCOPE is not decided: the agent's FIRST task is research (phase 0 below).  Deliver the list of relevant missions and the configuration each needs; the owner chooses.
3. SUBTRACT-AND-CAP (remove a module, close the exposed interface with a simple cap) is acceptable as a first approximation.  Where photographs or drawings can be found, compare against
   them; if the capped result is visibly too crude, propose a more sophisticated approach (modelled interfaces) for that part, and ask before spending effort on it.
4. AGENT: probably Codex CLI (the owner's ChatGPT subscription is under-used), Claude if more appropriate.  This file is agent-neutral.  Photographs and drawings are welcome as
   REFERENCES where they exist; there may not be enough good evidence for every date, so say plainly when a configuration rests on documents rather than pictures.
   Prefer NASA imagery (public domain: NASA Image and Video Library, the NASA 3D Resources and the Johnson Space Center Digital Image Collection, the Mir-era Shuttle photography); do not
   paste third-party-copyright images into textures.

### Phase 0 -- research first, before any modelling (deliver as `RESEARCH-NOTES.md` in your copy)
a. Which Shuttle missions rendezvoused or docked with the ISS (STS-88 ... STS-135) and Mir (STS-63, 71, 74, 76, 79, 81, 84, 86, 89, 91), and which Hubble servicing missions (STS-61, 82, 103, 109, 125)?
   For each, the target's configuration at rendezvous AND at the end of the docked period (the station changes during a docking: arrays deployed or retracted, modules moved, visiting
   vehicles).  Cite the sources (NASA mission reports and press kits, ISS Assembly Status / Flight Summary, Mir Hardware Heritage RP-1357, Hubble Media Reference Guides).
b. A DAMAGE INVENTORY by date for each vehicle: S1 radiator (when did the face-sheet peeling appear, what exactly is the model showing); Spektr (the Progress M-34 impact on 25 June 1997: hull
   puncture, solar array damage, the hatch cut off); also P6 array (torn blanket, October 2007), the Mir Kvant-1/Priroda/Kristall array problems, the Mir cooperative array, Hubble's
   torn MLI and the Hubble SA2 problem before SM3B; anything else you find.  For each: date, location, what it looked like, a photo reference if any.
c. Photo evidence: for each configuration you propose, list the best photographs or drawings (NASA image IDs / URLs) that show it, or say there are none.
d. The recommended list of models to build (keys, states), ranked by the number of Shuttle missions each serves and by how much the current model is wrong for them.
Stop after phase 0 and report; the owner decides the scope.
