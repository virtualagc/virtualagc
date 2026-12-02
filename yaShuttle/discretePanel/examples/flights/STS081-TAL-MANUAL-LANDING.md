# A manual landing at Ben Guerir, no MLS (STS-81 TAL)

Written 2026-12-02 for the demonstration of a piloted TACAN-only landing.  Everything here is what the scripted "crew model" in
`fly_sts134.py` (`FLY_CREW_LATERAL`, `FLY_CREW_PITCH`, `FLY_CREW_ROLLOUT`) does, which landed soft and on the centreline in
tests; the numbers are its numbers, to be flown by a person with the same controls.  The crew model is a display aid, not
PASS and not a record of how a crew flew it.

## The setup

* Run the scenario with `--pilot`: the setup (TACAN to AUTO, the altimeter setting) stays automatic; CSS, landing gear, drag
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
   flares: you fly the path.  Hold the glideslope to about 3,000 ft, then **preflare**: ease the descent rate to about 20 ft/s
   by 300 ft, a sink rate of 12 ft/s; the angle of attack follows the speed, about 5 to 9 degrees.
4. **Speedbrake**: at TAEM it is PASS's.  To fly it, press TAKEOVER on `sbtc.py` and move the lever; open is aft (more drag,
   steeper path).  The F2 SPD BK/THROT AUTO/MAN pushbutton gives it back.
5. **Landing gear**: ARM below 2,000 ft, DN below 300 ft above the ground (it takes about 6 s to lock).
6. **Flare** from about 190 ft: bring the sink down to about 2.5 ft/s at the wheels.  The crew model's touchdowns were 166 to
   212 knots, 1 to 4 ft/s; the gear limit is much higher, a hard landing is a miss of the flare, not of the gear.

## Touchdown and the rollout

* **Main gear contact**: stop the pitch input; let the nose come down to the runway under control.  Do not hold the nose up.
* **Drag chute**: ARM and DPY at main-gear touchdown.  JETT it below about 60 knots.
* **Nose-wheel steering**: select NWS 1 once the nose gear is down (the L2 panel).  The rudder pedals then steer the nose wheel
  (PASS's rudder pedal input, ROLL/YAW CSS); small and slow inputs.  The aim is the centreline.
* **Brakes**: toe brakes once the nose is down and below about 120 knots; both together for the stop, left or right to steer.
* The runway is 200 ft wide with 25 ft shoulders on each side; 13,720 ft long on runway 36 (Flight Maps and Charts: BEN-1).

## What to expect and how it is scored

The scored quantities are the offset from the centreline at **touchdown** (not at the stop: steering after contact hides a
poor touchdown), the sink rate and the speed.  Pass: within 100 ft of the centreline, under 6 ft/s.  The shoulder (100 to 125 ft)
is a marginal landing; beyond it, a miss.  PASS flying the same approach alone on TACAN lands short of the runway and hard:
that is the contrast the demonstration shows.

Not verified: the pilot's cues (what the displays show on a TACAN-only approach), which this file does not claim to describe;
the window controls of `sbtc.py` and `pedals.py` have only been run headless.
