# Shuttle environmental audio implementation plan

Build an optional Python 3 process in this directory for the sound at the selected crew station. Start with the continuous cabin background and individual cockpit actions. Record the inputs so the same flight can be remixed for a video. Keep radio traffic, narration and existing caution-and-warning (C&W) tones outside this program.

The [discussion](shuttle-acoustics-discussion.md) supplies leads and priorities. Stage 1 findings and unresolved claims are in [research.md](research.md), with [inventory.json](inventory.json), [schema](inventory.schema.json), [probe](probe.py) and [Linux fixture](fixtures/linux.jsonl). The file names, CLI and test tolerances below are proposals.

## Crew station selection

Launch under simulatePASS with its child environment so flightwizard selections apply without a second prompt. Use [station.py](station.py) for the initial station, octave targets and control filtering. Follow [the station protocol](research.md#crew-station-selection) throughout playback. Log initial state and timestamped changes for deterministic replay. Crossfade smoothly from the current band gains, including during rapid changes. Ignore repeat selections. Preserve active decay tails.

Test forward, aft, both and automatic handover through flightwizard, manager changes, script handovers and replay. Compare both single-station spectra with DTO 161 and Both with the per-band power mean. Check that one operation produces at most one click, including when both stations are displayed. Verify C&W remains independent.

## Required platforms

Linux, Windows 11, macOS and Raspberry Pi OS must each support live synthesis and playback, simulator event capture, offline WAV rendering and independent volume and mute. Treat Raspberry Pi OS as a separate performance and installation target. Record the Pi model, CPU architecture and OS bitness used in testing.

Before committing to dependencies, prototype a continuous cabin stream with overlapping clicks on each platform. Start with NumPy, already listed in the Windows and Pi installation guides, and Python's wave module. Keep SciPy optional for analysis and offline filter design by shipping validated coefficients. Evaluate sounddevice/PortAudio as a shared output adapter. Verify installation, device sharing and latency on all four systems. If a host needs another output adapter, keep the same mixer and event format.

| Target | Live checks |
|---|---|
| Linux | Test the desktop audio server and simultaneous C&W playback. |
| Windows 11 | Test WASAPI shared mode alongside winsound and launch from PowerShell. |
| macOS | Test Core Audio alongside afplay and verify multicast coexistence with other listeners. |
| Raspberry Pi OS | Test actual audio hardware under full simulator load. Benchmark buffer sizes, CPU headroom and sustained underruns. |

Document tested Python versions, native libraries, install and launch commands per OS. Avoid shell pipelines and external players in the synthesis path. Honor NSTS_NO_AUDIO for live output. Test multicast socket reuse, shutdown and device failure on every platform. Keep offline rendering usable without an audio device or playback library.

## 1. Establish the evidence and available signals

Maintain two linked deliverables here, `research.md` for findings and uncertainties and `inventory.json` for versioned sound definitions. Start with a row for every sound family below. Validate the inventory against a schema and use stable IDs in code and tests.

1. Check [DTO 161](https://ntrs.nasa.gov/citations/19820007838), Table 18-1 and the STS-1 final mission report against the transcript. Transcribe both stations separately and double-check frequencies, units, weighting, operating conditions and page numbering. Cross-check [NASA/SP-2015-624](https://ntrs.nasa.gov/citations/20160000818), chapter IV, the [noise control paper](https://ntrs.nasa.gov/citations/20090043801) and [STS-50 report](https://ntrs.nasa.gov/citations/19940009488) for configuration changes. Separate measurements from requirements and predictions.
2. Follow the linked SMS presentation and O'Connor interview to seek actual synthesizer settings or acceptance tests. Check Young's account in context, the vibration paper, instrument history and hardware manuals. Look for original NASA cockpit or DFI recordings with identifiable conditions. Log timestamps, microphone position, processing, contamination and reuse rights. Use only material with documented redistribution permission for shipped samples.
3. Record each claim as confirmed, contradicted or unresolved with title, identifier, URL, printed/PDF page, figure or timecode. After checking the named leads and a focused follow-up per unresolved family, publish gaps and proceed. Reopen when new evidence appears.

Each entry needs source and listener locations, applicable vehicles, era and equipment, trigger and stop conditions, simulator field and units, spectrum and level reference, envelope, parameter dependencies, synthesis method, default gain/enabled state, citations and confidence. Use null for unknowns. Grade individual parameters where evidence differs. A denotes onboard recording, B flight measurement, C documented SMS model, D eyewitness description, E hardware-based inference and F speculation. A measured spectrum can accompany an inferred waveform. Keep F muted. Record the reason for every estimated value.

In parallel, build a receive-only probe and small timestamped fixtures. Check these local integration points against a running session before depending on them.

| Local source | Use and limits |
|---|---|
| ../discretePanel/crewscript.py send_record and recordscript.py | Join the existing multicast group on port base + 89 using discretes.py settings. Parse tab-separated source and action directly. The saved crew script rounds times and groups keys. Ignore context lines such as gpc N. |
| ../discretePanel/stsKeyboard.py, MEDS2.py, panelO6.py | Trace keys, edgekeys, pushbuttons, toggles and detents to the point where an operation takes effect. The recording feed covers human input only. Verify which controls it omits. |
| ../yaGPC2/src/mdmdev.c truth_publish and ../discretePanel/portview.py | Follow the multicast listener pattern on base + 98. TRU1 starts with big-endian vehicle seconds, nominally every 50 ms of vehicle time when dynamics and crew communications are active. Wheel height and ground speed are available. Height alone cannot establish wheel loading. |
| ../discretePanel/scriptclock.py and simulatePASS.py | Reuse rate-file conventions and port selection. Test sessions with no truth feed and multiple simultaneous port bases. |
| ../yaGPC2/src/vehdyn.c and mdmdev.c | Trace jet on-time accumulation through actual propulsion gating. Check available messages before adding any. Cumulative seconds and periodic TRU1 snapshots cannot locate every pulse. Inspect SUB1 for equipment state and units. |

## 2. Build the standalone renderer

Implement `environmentalAudio.py` with separate input adapters, event log, synthesis/mixer and output modules. Keep simulator imports out of the renderer. Start with a hand-authored fixture, then use captured events. Proposed commands from this directory:

```sh
python3 environmentalAudio.py demo --seed 42 --wav demo.wav
python3 environmentalAudio.py live --port-base "$PORT_BASE" --record flight.jsonl
python3 environmentalAudio.py render flight.jsonl --clock wall --wav flight.wav
```

* Log a header with schema, engine and inventory versions/hash, profile, initial state, sample rate, seed and mix settings. Store ordered events with sequence, monotonic elapsed nanoseconds, vehicle time when available, time quality, source, type, ID and values with defined units. Include clock anchors, gaps, resets and an end marker for trailing ambience. Preserve the inventory revision used.
* Default video replay to elapsed wall time, with an explicit video sync marker or offset. Also offer vehicle-time rendering for normal-speed review. Interpolate between valid anchors, split on restore or backward jumps and flag unclocked segments. Keep wall replay available throughout. Document ordering for equal times and paused actions. Keep live cabin pitch steady during rate changes and pauses. Never play a backlog of stale clicks after a stall.
* Use fixed blocks, sample offsets within blocks, persistent filter state and seeded random streams per source. Mix in floating point with headroom, smooth level changes and count peak protection events. Provide master and family gains, mute, and independent stereo WAV export. Use 48 kHz stereo signed 16-bit PCM to match ../discretePanel/cwaudio.py. Use the output adapter selected in the platform trials.
* Fit filtered noise to the selected octave-band **relative power** targets. Set one documented playback gain independently of SPL. Preserve measured differences across profiles. Add tones only with support and subtract their energy from the corresponding noise bands. Treat the measured total as the whole background until individual equipment contributions can be separated.
* Synthesize short filtered impulses with damped resonances for mechanical actions. Distinguish key, switch and detent only where the input identifies them. Generate isolated examples, a cabin-only minute and a mixed demonstration. Label approximations in the report.

## 3. Connect and expand in stages

First run manually alongside simulatePASS with the same port base. Use a bounded input queue and separate audio and file writers. Count drops and underruns, expire stale state safely and resume from a state snapshot without replaying old transitions. Audio failure must leave the simulation and C&W running. Keep recording available without playback. Test simultaneous use with recordscript and C&W before offering opt-in launch and cleanup via simulatePASS/manager.

For scripted flights, trace the common action handlers in the three UI programs. If required, add a small optional multicast notification there for executed actions, including manual ones. Allocate an unused offset after auditing ports. Select one feed per action family to prevent duplicates. Leave send_record semantics intact. Exclude initial panel painting, state refreshes and rejected commands. Verify one click per actual operation even when a script sends a string of keys.

Expand according to evidence and signal availability. Use configuration profiles for equipment and era, with explicit overrides and a documented generic fallback. Never schedule effects by mission elapsed time.

| Order | Trigger and model | Condition for enabling |
|---|---|---|
| 1 | Forward primary RCS effective onset drives a distinct muffled impact with decay. Level remains unknown. | Verify individual effective firings, including short pulses and inhibited jets. If necessary export buffered timestamped transitions from the dynamics model outside the GPC execution path. Account for optional jet delay when checking against integrated command seconds. |
| 2 | SSME/SRB thrust and altitude shape broadband launch noise. Mach and dynamic pressure shape airflow. Keep SRB and ET separation silent for STS-1 per crew observations. Require specific evidence for any audible separation cue. | Verify signals and interior spectra by phase, including aborts. Avoid double-counting combined launch measurements. |
| 3 | Gear movement, weight-on-wheels edges and loaded wheel speed drive deployment, impact and rolling noise | Check gear cycling, bounce, rollout and stop. Use ground speed only as a documented proxy while loaded. |
| 4 | Fan, pump and APU states drive ramped noise and harmonics. Instrument movement drives motor sounds on applicable panels. | Require equipment mapping and rebalance the cabin total. |
| Deferred | Verniers, aft primary RCS and OMS | Keep silent pending evidence of audibility. Vibration acceleration alone gives no cabin SPL. |

## 4. Acceptance and stopping point

Automate these checks in `tests/` and save results, host details and reproduction commands in `validation.md`.

* Measure the cabin-only WAV with an independent octave-band analyzer. Compare 63 Hz through 8 kHz against verified data after one common gain adjustment. Target ±2 dB per band over 60 seconds. Report weighted totals separately and investigate discrepancies without forcing a fit.
* Render the same log twice in a pinned environment and compare PCM hashes. Check duration and scheduled offsets within one sample of logged times, including block edges. Test overlapping events, silence, malformed packets, loss, pause, rate changes, restore and missing devices. Require no clipping or nonfinite samples.
* Compare manual and scripted runs with action counts and video markers. Measure actual live latency separately from replay precision. Aim for under 100 ms at the 95th percentile at normal speed. Check warning audibility with all four existing tones and independent environmental mute.
* Repeat the same representative flight with audio off and on. Compare CPU, memory, achieved simulation rate, timing warnings, drops and underruns against repeated baseline variation. Require no new simulator timing failures and zero underruns during a ten-minute normal-speed test. Test at least two mission configurations and one off-nominal sequence.

Finish the first release when the cited inventory and report, cabin and control demos, live manual and scripted integration, event capture, deterministic WAV replay, automated checks and usage instructions are reproducible. Require a passing validation record on all four platforms before declaring compatibility. Compare timing, levels and spectra across hosts, allowing for floating-point differences. Mark unavailable hosts as pending and continue independent work. Include a short listening comparison for final balance and list missing signals. Treat the expansion rows as follow-up work in order, so an unavailable propulsion source cannot delay a usable video soundtrack.
