# Why didn't I hear that in the Shuttle simulation?

The simulation presents sound from inside the flight deck. A camera near the launch pad or runway would hear something quite different. The mix combines synthesized sounds, crew observations and estimates. These answers describe environmental audio version 0.8. Earlier videos can differ.

## Why no bang when the solid rocket boosters (SRBs) separate?

The STS-1 crew saw a flash at separation and reported no accompanying noise. They also reported that the booster roar had already faded away. The simulation models the roar and its decline without adding a staging bang. [STS-1 crew report, p. 124](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=131)

## Why no sound when the external tank (ET) drops away?

The STS-1 crew reported no noise or acceleration cue from tank separation. The main engines falling quiet at cutoff is a separate event. [STS-1 crew report, p. 125](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=132)

## Shouldn't the pyrotechnics make a noise?

Whether the crew could hear a particular device depends on how the impulse reached the cabin. The simulation has no generic explosion effect. NASA's training simulator did include pyrotechnic cues, but its equipment list doesn't identify a sound for every event. [Shuttle Mission Simulation, Aural Capabilities, p. 19](https://www.ibiblio.org/apollo/Shuttle/Presentations/Introduction%20to%20Shuttle%20Mission%20Simulation.pdf#page=21)

## Why are orbital maneuvering system (OMS) burns silent?

On STS-1 the crew could feel acceleration during the two single-engine burns OMS-3 and OMS-4, but reported hearing nothing. The simulation leaves OMS burns silent. Those observations don't establish how every dual-engine burn sounded. [STS-1 crew report, §4.4.1.3](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=134)

## Why can't I hear the reaction control system (RCS) thrusters?

It depends on the jet. The STS-1 crew heard no cabin noise from the small vernier jets. They distinctly heard and felt the larger primary jets in the nose. **The missing forward primary jet sound is a simulation limitation.** The aft jets also have no separate effect, and their sound at the flight deck remains less certain. [STS-1 crew report, pp. 127–128](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=134)

## Why is gear extension so quiet? Shouldn't I hear the doors and locks?

The STS-4 crew said deployment “could be felt, but not heard.” Version 0.8 uses a subtle six-second vibration as a stand-in for that sensation. Older versions could have only the button click. The nose-gear assist fires during normal deployment, but the mechanism description gives no cabin sound level. [STS-4 crew report, A-37](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/JSC-18553%20-%20STS-4%20-%20Orbiter%20Mission%20Report%20-%20Supplement.pdf#page=48) · [Gear timing and STS-115 video analysis](gear-deployment-evidence.md)

## Why do the landing sounds occur at different times?

The left main, right main and nose gear can take weight at different times. The simulation follows each gear's actual loading, including recontact after a bounce. Tire scrub and rollout rumble are estimates. They require a simulator build that sends weight-on-wheels data. [Landing model notes](research.md#landing-and-docking-in-version-05)

## Why does the wind noise change or disappear?

Rushing air follows atmospheric loading. Orbital speed alone doesn't produce a roar in near vacuum. On descent the STS-1 crew felt buffeting near Mach 2 that peaked around Mach 0.9 and disappeared below about Mach 0.6–0.7. The simulation translates that vibration into a low rumble. The underlying airflow sound can continue through approach. [STS-1 crew report, p. 138](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=145)

## Why isn't there a bang when a main engine (SSME) fails?

Each engine's contribution follows its chamber pressure. A shutdown reduces the roar as pressure falls. An engine-out indication by itself doesn't tell us that an explosive failure occurred. The individual engine tones and their loudness are estimates. [Propulsion model notes](research.md#version-04-propulsion-and-evidence)

## Are the ISS docking and undocking sounds authentic?

The timing follows simulated contact, capture, ring motion, mating and release. The sounds are estimates. We have no calibrated Shuttle flight-deck recording establishing the level of each latch or hook. [Docking model notes](research.md#landing-and-docking-in-version-05)

## Why is there a hiss even in orbit? Where are the fans, pumps and valves?

Air circulation and equipment continue operating in orbit. The background spectrum uses STS-1 measurements, with a quieter playback setting to make other cues easier to hear. The simulator doesn't separately reproduce each fan, pump or valve. [STS-1 Medical Report, Table 18-1](https://ntrs.nasa.gov/api/citations/19820007838/downloads/19820007838.pdf#page=74)

## Why can't I hear the auxiliary power units (APUs)?

There is no separate APU sound yet. An approach test report describes airframe noise masking a whine audible outside. That test involved a carrier aircraft, so it cannot settle what crews heard on an orbital mission. [Approach and Landing Test report, §4.1.4](https://ntrs.nasa.gov/api/citations/19780002256/downloads/19780002256.pdf#page=39)

## What about tape drives, instrument servos and cockpit switches?

Tape initialization was audible on equipped vehicles. That sound is missing from the simulation. We have less evidence for individual instrument servo sounds. The simulation does synthesize keyboard, bezel, pushbutton, switch and rotary clicks for supported controls at the selected station. [The Legacy of Space Shuttle Flight Software, PDF p. 30](https://ntrs.nasa.gov/api/citations/20110014946/downloads/20110014946.pdf?attachment=true#page=30)

---

For a specific video, the first line of its environment-*.jsonl file records the engine version, station, starting mix and sound inventory. Later levels and station events can change what was audible. An enabled effect still requires the relevant telemetry. The log cannot confirm what the screen recorder captured. [Current inventory](inventory.json) · [Source notes](research.md)
