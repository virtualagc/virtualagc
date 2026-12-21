# Shuttle flight-deck sound evidence and simulator inputs

Stage 1 supports a first renderer with a measured cabin spectrum and estimated control clicks. The most promising additional cue is the forward primary RCS. The STS-1 crew explicitly used its sound to distinguish jet selections. Wait for effective firing events before enabling it. Leave separation, OMS and verniers silent in the STS-1 profile.

## Reading the inventory

[inventory.json](inventory.json) contains version 1 definitions checked against [inventory.schema.json](inventory.schema.json). Reference keys in each row point to the bold labels below. The ibiblio links correspond to PDFs read from the local master under `~/Desktop/sandroid.org/public_html/apollo/Shuttle/`. For other documents I used available indexed text, tables and figure descriptions. No recording was sampled or copied.

Grades apply to individual claims. A means onboard audio, B flight acoustic measurement, C simulator documentation, D crew account, E engineering inference and F unsupported speculation. C for a cue establishes SMS inclusion only. The model grade covers the proposed rendering, including conservative decisions to omit sound. A qualitative observation cannot supply a calibrated envelope. No A-grade waveform was established. Null means unknown or unassigned. Enabled marks proposed eligibility with a matching configuration and valid event. All gains are unset until Stage 2 selects a common digital reference. An absent input means no transient.

## Cabin baseline

**dto** — Confirmed in the [STS-1 Medical Report, DTO 161, Cabin Acoustical Noise](https://ntrs.nasa.gov/api/citations/19820007838/downloads/19820007838.pdf#page=74), Table 18-1, printed 79, PDF 74. On mission day 1 the crew used a handheld meter before the first sleep period. Both flight-deck rows agree with the discussion. The NC-50 row is a criterion. The eight columns are linear octave-band SPL in dB, with a separate overall A-weighted reading.

| Station | 63 Hz | 125 | 250 | 500 | 1000 | 2000 | 4000 | 8000 | dBA |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Between seats |54|58|55|55|58|53|48|42|60|
| Aft windows |63|61|55|59|63|57|51|46|66|

**survey** — [STS-1 Orbiter Final Mission Report, JSC-17378](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=60), §2.5.3, printed 53, PDF 60, confirms nominal activity, forward seated ear height and aft W7–W8 placement. Its frequency list skips 500 Hz. Keep that band from the explicit DTO table. The [crew account, printed 134, PDF 141](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=141) gives 62 and 65 dB with curtains installed, without specifying weighting there. The difference is unresolved. Do not average the accounts.

Start with seeded independent noise bands. For level L and a common reference R, target RMS proportional to 10^((L−R)/20) after filtering. Measure the sum and correct for filter overlap. The two stations are alternative listening positions. With nominal octave A corrections of −26.2, −16.1, −8.6, −3.2, 0, +1.2, +1.0 and −1.1 dB, power summation gives 60.78 and 65.19 dBA. This approximate check uses band centers and rounded levels. Preserve the original readings separately. Physical SPL does not determine dBFS.

**sp** — Confirmed in Goodman and Grosveld, [Acoustics and Noise Control in Space Crew Compartments, NASA/SP-2015-624](https://ntrs.nasa.gov/api/citations/20160000818/downloads/20160000818.pdf#page=190), ch. IV, PDF 190, 208 (Figs. 43–44 discussion), 227 (Table 9). Fan models distinguish inlet and outlet noise, mounting vibration and casing radiation. May 1980 KSC tests after IMU muffler changes found the cabin fan prominent. Those ground results do not isolate flight components. STS-57 center flight-deck readings of 72 and 62 dBA had different radio activity. Avoid using either as pure machinery noise.

**noise** — [Noise Control in Space Shuttle Orbiter, NTRS 20090043801](https://ntrs.nasa.gov/api/citations/20090043801/downloads/20090043801.pdf#page=3), PDF 3, Source Control, confirms fans, water pumps and separators among multiple contributors. An eventual fan tone can use blade count × rpm / 60 Hz. No flight-specific tonal amplitude assigned. Deduct each modeled source's band power from the aggregate before mixing it back.

**sts50** — [An Evaluation of Noise and Its Effects on Shuttle Crewmembers During STS-50/USML-1, NASA-TM-104775](https://ntrs.nasa.gov/api/citations/19940009488/downloads/19940009488.pdf?attachment=true#page=50), PDF 50, confirms about 64 dBA and an aft airflow complaint. Its 63 dBA limit is a specification. No station-matched correction to STS-1 follows. Use STS-1 only as a labeled proxy for other missions.

## Propulsion and motion

**launch** — [JSC-17378, printed 124, PDF 131](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=131). Crew observations confirm distinct main-engine and booster ignition onsets, some intensification toward maximum dynamic pressure, and booster sound fading before staging. SRB separation had no reported sound. Avoid a generic explosion.

**flight** — [JSC-17378, printed 125, PDF 132](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=132) reports silent ET separation and a muffled impact and shaking from nose primary jets. [Printed 127–128, PDF 134–135](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=134), §§4.4.1.3 and 4.4.1.5 and preceding maneuver account, distinguish audible primaries capable of disturbing sleep from inaudible verniers. OMS-3 and OMS-4 produced perceptible acceleration without sound. These observations contradict treating forward primaries as uniformly barely audible. Try a low-pass impact exciting damped resonances once per effective onset. Leave frequencies, decay and level open.

**young** — Young and Hansen, [Forever Young (2012), searchable transcription](https://djvu.online/file/6DYE5urtqChpo), White Sands testing and STS-1 jet-driver passages. Both the general low-audibility recollection and a much stronger specific nose-primary description occur. Edition pagination unresolved. Prefer the contemporary crew report. Aft primary audibility remains uncertain.

**vib** — [Basic Features of the STS/Spacelab Vibration Environment, NTRS 19950007796](https://ntrs.nasa.gov/citations/19950007796), abstract. Confirmed approximate vernier acceleration of 10⁻⁴ g, primary and OMS up to 10⁻² g and structural modes around 1–10 Hz. These give neither audible pitch nor pressure.

**standard** — [NASA-STD-3000 Vol. I, Fig. 5.4.2.1.1-1](https://standards.nasa.gov/system/files/tmp/MSIS%20NASA-STD-3000-V1_0.pdf#page=200), PDF 200, shows launch flight data with distinct interior and exterior curves. Digitize the interior curve from the original before fitting. It combines sources and cannot set isolated SSME, SRB or airflow gains.

**alt** — [Approach and Landing Test Evaluation Report, Captive-Active Flight Test Summary, NTRS 19780002256](https://ntrs.nasa.gov/api/citations/19780002256/downloads/19780002256.pdf#page=39), §4.1.4, PDF 39, reports airframe masking of ground-audible APU whine. Carrier flight limits generalization to orbital vehicles.

## Controls, simulator precedent and recordings

**dps** — [DPS Workbook, USA005350 Rev B](https://www.ibiblio.org/apollo/Shuttle/DPS%20Workbook.pdf#page=47), pp. 2-32, 2-36 and 3-22 (PDF 47, 51 and 79). Six bezel edgekeys, 32 momentary double-contact keyboard keys and weak GPC MODE detents are documented. Treat a keypress as one impact. A forceful snap for every switch would be misleading. Measured waveforms unresolved.

**controls** — [NASA digitized design study, NTRS 19730025096](https://ntrs.nasa.gov/api/citations/19730025096/downloads/19730025096.pdf#page=125), PDF 125, keyboard requirements discussion, lists rotary, toggle and pushbutton controls among design options. Final hardware and acoustic details require individual verification. Classify from panel metadata. Do not infer intermediate detents or locking releases from an end position.

**legacy** — [The Legacy of Space Shuttle Flight Software, NTRS 20110014946](https://ntrs.nasa.gov/api/citations/20110014946/downloads/20110014946.pdf?attachment=true#page=30), PDF 30, confirms audible initialization of electromechanical tapes. Restrict to installed equipment. No corresponding ADI/HSI sound verified.

**sms** — [Introduction to Shuttle Mission Simulation, August 12, 1983](https://www.ibiblio.org/apollo/Shuttle/Presentations/Introduction%20to%20Shuttle%20Mission%20Simulation.pdf#page=21), printed 19, PDF 21, Aural Capabilities, confirms Link Poly-Voice, concealed speakers at both stations and pump, blower, valve, airflow vibration, thruster, pyrotechnic, gear and contact cues. [Bryan O'Connor oral history, March 17, 2004](https://www.nasa.gov/wp-content/uploads/2025/08/oconnorbd-3-17-04.pdf#page=6), p. 6, confirms early tuning by Apollo recollection. Searches for Link Poly-Voice programming and SMS aural acceptance tests yielded no verified settings. Rolling noise remains speculative.

**Recording leads** — JSC-17378 §2.5.3 confirms five DFI microphones. DTO 161 explicitly excludes those data. No usable cabin time series located. Payload-bay measurements are unsuitable. The [STS-135 cockpit edit, Retro Space HD](https://www.youtube.com/watch?v=KIYUe8agiRM) description identifies left commentary and right cockpit audio from launch through ET separation, aligned by speech with possible duplicates. Channel isolation is untested. Exact clean timecodes, microphone position, audio processing and redistribution rights remain unresolved. No asset selected. Revisit if an original track or SMS specification surfaces.

## Simulator observations

Run `python3 -B probe.py --port-base 6900 --seconds 10` beside a session, substituting its actual base (on Windows use `py -3`). Redirect stdout to save JSON Lines. The probe imports the adjacent discretePanel modules, joins their loopback multicast group and sends nothing. Each elapsed_ns is local monotonic receive time. Records are observations, including repeats. They are not yet the Stage 2 replay format.

| Offset | Observed or traced fields | Interpretation |
|---|---|---|
| +89 | crewscript.send_record, UTF-8 source, tab, script line | Ignore gpc context for clicks. Preserve column separately if needed for positioning. No source timestamp. |
| +98 | mdmdev.c truth_publish TRU1, big-endian doubles 0, 15, 16 | Vehicle seconds, main wheel height in ft and ground speed in kt. |
| +110 | subsys_publish SUB1 doubles 0, 1–2, 7–9, 19 | Vehicle seconds, OMS L/R percent, main engine C/L/R percent and mission elapsed seconds. Do not use modeled tank pressures for firing detection. |
| +100 | veh_status_publish FF1 type 10, card 0, channels 0 and 1 | Channel 0 bit 0x4000 is deployment command state. Channel 1 masks 0xa800 and 0x5400 indicate up and down locks. Seed silently and suppress repeats. |

In ../discretePanel, stsKeyboard.py records after a successful bus send. MEDS2.py _userEdgekey records before handleEdgekey. panelO6.py _recording wraps setters and suppresses scripted actions, selected echoes and releases. Its _rec_ctl distinguishes button and switch. A recorded request alone does not establish a changed state. For script coverage observe actual keyboard sends in panelO6, edgekey execution in MEDS2 and accepted setter changes before _rec_quiet suppression. Keep recorder semantics intact. scriptclock.py uses the rate file before truth then freezes on missing truth. Log wall time independently for video and identify clock resets.

In ../yaGPC2/src, run.c opens crew sockets with --discretes. mdmdev.c publishes during device processing with dynamics enabled. The 0.05 s threshold is a minimum target interval. vehdyn.c vehdyn_set_fire_words decodes commands. Force computation also requires jetAge at least jet_delay_s() and positive module propellant. onSec counts commanded wet time even during configured delay. Export effective transitions if needed and adjust validation for delay. vehdyn_air_data returns false above its altitude limit. vehdyn_gear supplies true wheel flags internally to mdmdev.c. These are absent from the decoded TRU1 and VEH fields. Equipment commands alone do not prove operation. No verified individual fan, pump, separation or SRB thrust feed selected.

**Linux test** — A separate yaGPC2 process resumed the local ben-pilot-app GPC1 capture with matching panelO6 state under Xvfb, port base 32700, real time, discrete and BCE networking, YAGPC_MDM_DEVICES and YAGPC_VEHDYN enabled. Without the panel the GPC waited in HALT. With it, RUN produced 31 TRU1, 31 SUB1 and 20 VEH observations during a three-second probe window with a two-second emulator run. TRU1 vehicle intervals ranged from 54.948 to 65.073 ms, median 59.978 ms. [Fixture](fixtures/linux.jsonl) preserves the first nine records. The EXEC line was injected via send_record solely to test recorder transport. It was not a GUI action or a flight command. The snapshot test verifies transport only. Live scripted actions, nonzero thrust, gear transitions, other missions and Windows 11, macOS and Raspberry Pi OS remain untested.

Run `python3 -B -m unittest test_stage1` with the Python jsonschema package for development checks. The probe itself uses no audio library.

## Crew station selection

In ../discretePanel, flightwizard.py passes --station directly for snapshot launches or through examples/flights drivers. Both becomes all. simulatePASS.py resolves auto to all initially and exports NSTS_STATION to children. Use the resolved value because drivers can select stations themselves. The launcher only sends an initial station command for single stations. A separately started probe cannot inherit another process's environment. Use --station fwd, aft or all for a late start if the current selection is known.

manager.py set_station sends both control and MEDS notifications. Listen only to crewscript.CONTROL_OFFSET (+92), like the manager listener. Accept station fwd, station aft and station all. Ignore raise and hands messages. For example, fly_rndz134.py can raise the aft controller while keeping both stations visible. The probe emits an initial station at time zero and records subsequent commands, including repeats. The earlier Linux fixture predates this field. UDP does not guarantee delivery.

Forward and aft use the DTO rows directly. Both uses a single noise generator with the arithmetic mean of the two linear powers in each band, an E-grade listening compromise. This keeps each band between the measured values and avoids doubling machinery. Do not normalize the stations independently.

For local clicks map KB1/KB2 forward and KB3 aft. Follow MEDS2.py for aft CRT4 and AFD1, and panelO6.py aft_station_panel for known panel locations. Suppress opposite-station clicks in single-station mode. Keep shared or unlocated actions once. Both admits either source once. These choices approximate locality without measured transmission losses. Vehicle events remain eligible at either station with their evidence limitations. The station setting never controls warning tones.

## Original version 0.3 ascent approximation

The main-engine envelope uses the square root of mean rated chamber pressure from SUB1 and attenuates with TRU1 wheel height. With a powered stack, ground speed above 0.02 kt near the pad signals liftoff. This is a proxy for release, not an individual SRB pressure transducer. In the STS-117 ECAL capture the pad was stationary throughout engine buildup. The first motion sample was about 0.05 vehicle seconds after the dynamics log reported release at 1313.398 s. Height rolls the booster contribution down to zero by 110,000 ft, with no separation impact. The threshold is an estimate chosen to fade before staging. It cannot model individual booster failures. A vehicle-time reversal resets the state. A gap of over two playback seconds without updated pressure or motion fades that contribution, including during long telemetry pauses.

Two independent filtered noise streams use broad peaks at 155 and 82 Hz with low-pass knees at 420 and 230 Hz. The lower component has a faster onset to distinguish liftoff from main-engine buildup. These choices, the 0.044 and 0.055 nominal RMS gains and soft saturation in ascent.py are engineering estimates for listening over cabin noise. The historical evidence in launch and standard supports the progression and broadband character, without establishing these frequencies or gains. Use the same propulsion contribution at either station pending stronger evidence.

## Ascent replay

STS-117 ECAL simulator capture, 20 December 2026. Using vehicle seconds 1303–1335 at normal speed, the mono channel RMS relative to full scale was −32.29 dB before ignition (seconds 1–4), −26.28 dB with main engines running (8–10), and −23.41 dB after liftoff (12–30). Peak was 0.262. In a separate 53-second wall-clock excerpt starting at elapsed second 797, the 0.2 and 0.3 versions gave −32.11 and −23.40 dB at 12–30 seconds. The new peak was 0.291. Neither excerpt needed peak protection. Automated tests cover cutoff, a failed pad start, pressure reduction, empty telemetry, reset, mute and reproducibility. Live audible ascent remains unverified.


## Version 0.4 propulsion and evidence

[STS-2 Orbiter Mission Report §3.1](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-2%20Orbiter%20Mission%20Report.pdf#page=130) places OMS and RCS firing measurements near the transducer noise threshold. [Figure 3-3](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-2%20Orbiter%20Mission%20Report.pdf#page=133) shows strong bass at the pilot seat on both flights. A text proximity search across 42 later mission report extracts found no clear crew account of an audible SRB or ET separation. OCR and vocabulary limit this search. Keep the STS-1 separation and OMS choices pending better evidence.

Independent center, left and right noise bands peak broadly around 155, 128 and 190 Hz. Each amplitude follows the square root of its own normalized chamber pressure with height attenuation. The spectral differences and extra midrange for small speakers are listening estimates. The sound is dual mono. No failure impact is assumed.

SUB1 field 19 (zero-based) follows simulated time from ignition. Gate on main thrust to exclude orbital MET epochs. Older logs use first motion under thrust and subsequent vehicle time. SRB_TIME and SRB_THRUST approximate the nominal yaGPC2/src/vehdyn.c SRB_T table from JSC-19041 Fig. 4.3-I. An exponential height factor reduces the interior contribution. There is no direct booster pressure feed, mission scaling or separation switch in this version.

Forward STS-117 simulation replay over the same 1–4, 8–10 and 12–30 s windows produced −32.29, −23.94 and −21.03 dBFS RMS. Excluding FFT bins below 300 Hz gave −34.81, −27.04 and −24.97. The failure replay starting at vehicle second 1523.398 measured −26.34, −27.70 and −29.15 dBFS at seconds 1–3, 8–10 and 14–16 respectively. No peak protection was triggered. These are digital playback levels only.

## Version 0.5

A silent isolated Linux build with review/yaGPC2-gear.patch and the ben-pilot-app snapshot supplied 31 TRU1 packets on base 58700. The airborne state decoded as zero weight, zero contacts, free and ring at 475.75 in. The flight did not land or dock. Tests exercise each mask, first state, telemetry gaps, reset, bounce, braking to a stop, missed capture, ring movement, hard mating, release and mute. Scripted forward landing and aft docking renders peaked at 0.228 and 0.215 without peak protection. Hardware listening and other platforms remain untested for these cues.

## Version 0.6

The cabin default is 15 dB below the original calibration. Forward ascent, forward landing and aft docking renders matched the three approved quieter-cabin examples byte for byte. A Linux Xvfb check exercised all six Manager sliders, mute, close/reopen and Defaults. A silent simulator integration test verified pre-start changes in the header and a subsequent levels event. Replays use a 20 ms ramp for changes. Physical playback and the other operating systems remain unverified.

## Version 0.7

The Linux TRU1 producer and observer were tested on an isolated port with audio output disabled. At the default orbital state 29 packets showed no aerodynamic load. An early direct run without the mass-memory model failed to restore the intended vehicle. A run with the model restored a post-landing development snapshot with anomalous ground motion, excluded from flight validation. The airborne STS-134 run8/cap7 snapshot instead yielded initial Mach 0.98781 and 71.186 psf, matching the independent rounded entry log (0.988 and 71.2). The scripted demonstration's isolated aerodynamic RMS is silent for the first second, −26.77 dBFS around second 16 and −31.69 dBFS from 20 to 21 s. Last second silent. No peak protection triggered. Linux Xvfb and silent integration checks exercised all seven sliders and reception before and after startup. No full mission or audio hardware test.

## Version 0.8

Replayed VEH and TRU1 excerpts from two STS-117 ECAL sessions with the current inventory. The 18:33 and 21:34 sessions showed 6.02 and 5.98 seconds in transit. No peak protection triggered. The integrated normal-speed synthetic approach differed from the approved preview by at most one 16-bit PCM count. Tests cover the six-second bound, early downlock, repeated words, restore, mute, command-light isolation and missing downlock. No live hardware playback test.
