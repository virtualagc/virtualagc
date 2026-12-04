# A manual landing at Ben Guerir, no MLS (STS-81 TAL)

Written 2026-12-02 for the demonstration of a piloted TACAN-only landing.  Everything here is what the scripted "crew model" in
`fly_sts134.py` (`FLY_CREW_LATERAL`, `FLY_CREW_PITCH`, `FLY_CREW_ROLLOUT`) does, which landed soft and on the centreline in
tests; the numbers are its numbers, to be flown by a person with the same controls.  The crew model is a display aid, not
PASS and not a record of how a crew flew it.

## The setup

* Since 2026-12-03 the same choice is `--pilot-mode manual` (everything yours), `--pilot-mode app` (the piloting app flies it, which is what
  `--crew-model` meant) or `--pilot-mode auto` (PASS), and the flight wizard offers it as `pilot` for the TAL, RTLS and landing scenarios (manual
  starts the lever and pedals windows).  `--site CODE` lands at another site from the tape's runway table.  The app now works at any runway; it
  uses the brakes button, not the toe brakes.  TACAN-only app run: 189.5 kt / 0.3 ft/s, +4,063 ft, Y -3, stop +11,036.
* Launch with `pilot_sts081_ben.py --tape T --navaids N --snapshot S --pilot --no-mls --hold-start` (manual, TACAN only); the same
  line without `--pilot` and `--no-mls`, on the MLS tape, is the autonomous landing.  Verified end to end only for the autonomous
  MLS case (201 kt, 2.0 ft/s, 0 ft off the centreline); the `--pilot` path ran in tal136 through `fly_sts134` directly.
  The setup (TACAN to AUTO at Mach 10, the altimeter setting) stays automatic; CSS, landing gear, drag
  chute, brakes, nose-wheel steering and the speedbrake are yours.  Add `--no-mls` for the TACAN-only case (the STS-81 tape
  built with `tools/make_sts081_ben_tacan.py` has BEN-118X at the field; the MLS one, `make_sts081_ben_mls.py`, is the
  autonomous demonstration).
* Controls (each a program of its own, `NSTS_BUS_PORT_BASE` / `--port-base` the same for all):
  `handcontrollers.py` (stick: pitch and roll; the 3D joystick or its window), `sbtc.py` (speedbrake slider and TAKEOVER),
  `pedals.py` (rudder and the two toe brakes; USB pedals once `pedal_enum.py` has written a profile, the window until then).
* The altimeter setting is the field's: for the 1997 day and the standard atmosphere the run uses, 30.12 inHg (HORIZ SIT item
  9).  An autonomous landing does not need it with MLS; TACAN-only does, or the baro height reads about 300 ft low.

## The approach (from about 45,000 ft out, 9,000 ft above the ground)

1. **TAEM** is PASS's: it brings the Orbiter to the heading alignment cylinder and onto final.  TACAN is the only position
   aid; it is good for a few hundred feet.
2. **Roll/Yaw CSS** when you are on final and below about 9,000 ft: press the commander's ROLL/YAW CSS pushbutton (F2).
   From now the stick banks the Orbiter; it holds the bank you leave it at.  Keep the runway centreline under the nose by
   **small** bank, 6 to 8 degrees at most; aim to be on the centreline by 3,000 ft out, because a late correction at low
   altitude costs the flare.
3. **Pitch CSS** at about 5,000 ft above the ground, with the Orbiter on the steep (19 degree) glideslope.  PASS no longer
   flares: you fly the path.  Hold the glideslope to about 3,000 ft, then **preflare**: the crew model reduces the sink linearly
   from the glideslope's (about 100 ft/s at 300 ft/s ground speed, 19 degrees) at 3,000 ft to 20 ft/s at 300 ft; the angle of
   attack follows the speed, about 5 to 9 degrees.
4. **Speedbrake**: at TAEM it is PASS's.  To fly it, press TAKEOVER on `sbtc.py` and move the lever; open is aft (more drag,
   steeper path).  The F2 SPD BK/THROT AUTO/MAN pushbutton gives it back.
5. **Landing gear**: ARM below 2,000 ft, DN below 300 ft above the ground (it takes about 6 s to lock).
6. **Flare** from 190 ft: bring the sink down to 2.5 ft/s at the wheels.  The crew model's touchdowns were 166 to
   212 knots, 1 to 4 ft/s; the gear limit is much higher, a hard landing is a miss of the flare, not of the gear.

## Touchdown and the rollout

* **Main gear contact**: stop the pitch input; let the nose come down to the runway under control.  Do not hold the nose up.
* **Drag chute**: ARM and DPY at main-gear touchdown.  JETT it below about 60 knots.
* **Nose-wheel steering**: select NWS 1 once the nose gear is down (the L2 panel; this location and the ROLL/YAW CSS pushbutton's, F2, come from the panel code's names `nws` and `ry_css_cdr` and were not checked against a drawing).  The rudder pedals then steer the nose wheel
  (PASS's rudder pedal input, ROLL/YAW CSS); small and slow inputs.  The aim is the centreline.
* **Brakes**: toe brakes once the nose is down and below about 120 knots; both together for the stop, left or right to steer.
* The runway is 200 ft wide with 25 ft shoulders on each side; 13,720 ft long on runway 36 (Flight Maps and Charts: BEN-1).

## What to expect and how it is scored

The scored quantities are the offset from the centreline at **touchdown** (not at the stop: steering after contact hides a
poor touchdown), the sink rate and the speed.  Pass (a proposal, not a rule): within 100 ft of the centreline, under 6 ft/s.  The shoulder (100 to 125 ft)
is a marginal landing; beyond it, a miss.  PASS flying the same approach alone on TACAN lands short of the runway and hard:
that is the contrast the demonstration shows.

`NAV EDIT TAC`: PASS counts every navigation pass below 140,000 ft in which TACAN is not processed, and annunciates the message
after more than 7.  The TACAN units' data are good from Mach 8.4, so TACAN must be AUTO (SPEC 50 item 19) before 140,000 ft; the
driver keys it at Mach 10.  Keyed later (it was, at Mach 5) the message appears about 40 s after the crossing; the landing is not
affected.  `FCS SAT POS` came from the crew model's flare pulses; its limits (0.25 up, 0.15 down) keep every elevon under 12 degrees.

Not verified: the pilot's cues (what the displays show on a TACAN-only approach), which this file does not claim to describe;
the window controls of `sbtc.py` and `pedals.py` have only been run headless.
