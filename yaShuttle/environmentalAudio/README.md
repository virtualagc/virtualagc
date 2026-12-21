# Shuttle environmental audio

See [Viewer questions about missing or subtle sounds](sound-questions.md) for short explanations and links to crew reports.

The Python 3 renderer can run standalone or with a simulator that includes the Stage 3 launcher patch. Start by generating the 15-second demonstration below. It begins forward, moves aft at 5 seconds, selects both stations at 9 seconds and returns forward at 13 seconds. Listen for the rise in cabin ventilation noise aft. The demonstration is scripted for comparison. Recorded flights use their own events.

## Getting started

Offline rendering requires NumPy. Monitoring also uses sounddevice and a shared PortAudio output. Use the simulator's Python environment or a separate virtual environment. Suggested setup commands follow. Only the Linux path has been exercised here.

| System | Setup |
|---|---|
| Linux (Debian family) or Raspberry Pi OS | Install python3-numpy and libportaudio2 with apt. For monitoring use a virtual environment with system site packages and install sounddevice there. |
| Windows 11 | Run `py -3 -m pip install numpy sounddevice` and substitute `py -3` for `python3` below. |
| macOS | Run `python3 -m pip install numpy sounddevice` in a virtual environment. |

Run in this directory. WAV output paths are overwritten. Event logs require a new filename.

```sh
python3 environmentalAudio.py demo --seed 42 --wav example.wav --play
python3 environmentalAudio.py demo --only cabin --station aft --wav aft.wav
python3 environmentalAudio.py demo --only keyboard --wav key.wav
python3 environmentalAudio.py render fixtures/linux.jsonl --wav captured.wav
python3 environmentalAudio.py render fixtures/demo.jsonl --save-log example.jsonl --wav mix.wav
python3 environmentalAudio.py render example.jsonl --controls -6 --offset 0.25 --wav video.wav
```

Use --only with cabin, keyboard, edgekey, button, switch or rotary. Cabin examples default to 60 seconds and isolated clicks to one second. Use --seconds to change these durations. The isolated click begins at 0.25 s. The locally generated demos directory contains all five clicks, all three cabin profiles, the mixed track, a short probe replay and a synthetic station handover captured over multicast.

Set --master, --cabin, --ascent, --controls, --landing or --docking to a gain in dB (−100 through +24) or mute. Version 0.6 defaults to −15 dB for the cabin and 0 dB elsewhere. For the original octave calibration check use --cabin 0. A nonzero protected sample count indicates that the mix hit the safety ceiling. Reduce the relevant gain. Start with low playback volume. The files preserve relative levels without calibrating speaker SPL.

## Flight wizard integration

With the companion discretePanel changes installed, select **ambience** in the wizard or add `--set ambience=True` to the usual flightwizard command. The default is off. Direct simulatePASS launches can use `--environmental-audio`. Install NumPy and sounddevice for the interpreter that runs the simulator. The observer follows the selected station and subsequent handovers. Manager **Environment** buttons mute or resume the monitor without affecting the event log or caution and warning (C&W). The simulator's global NSTS_NO_AUDIO=1 disables managed startup, including event capture.

In the Manager select **Environment → Levels** for seven sliders. The left endpoint mutes that channel. Defaults restores the quieter cabin mix. Changes apply immediately and last for this run. Done returns to the main panel. Master affects only environmental sound. The separate warning tones are unaffected. Changes made before startup go into the log header and subsequent changes become replay events with a 20 ms gain ramp. Explicit render options override the corresponding recorded channels. Older logs with a mix header retain their saved gains. For a checkout with the initial panel integration (6d873f795), review/airflow.patch supplies the Manager levels, gear mask and air data. It includes the gear patch.

While the launcher arranges windows or waits for Enter, the managed observer remembers station and monitor changes without opening a playback device or starting a recording. With hold enabled, the vehicle launch after Enter or session go releases audio. Automatic starts release it after window placement with a running GPC. Cancelling a held run leaves no replay file. A restore that starts the vehicle also releases the initial hold.

Managed recordings use environment-PORT-TIMESTAMP.jsonl in the simulation log directory. At 32 MiB the log ends with capped=true and monitoring continues. To capture longer flights independently use standalone live mode. A managed process without a working audio device exits before binding the flight telemetry ports. Check environmentalAudio.log for diagnostics. Loss of the launcher's stdin pipe ends the observer even if the parent dies.

The enhanced observer reads keyboard scan codes on base +31 through +33 and executed panel/MDU notifications on +112. It ignores the human recorder feed in that mode. Scripts and manual inputs therefore share the same sounds. Standalone observers of patched sessions need NSTS_ENV_AUDIO=1 in their own environment to select these feeds. Avoid running two monitors. Existing C&W stays in panelO6 and cwaudio. Its sound is mixed by the host and is absent from environmental WAVs.

## Optional live observer

Without the launcher patch, manual observation is available. From a separate terminal use the session's port base and current station, for example:

```sh
python3 environmentalAudio.py live --port-base 6900 --station fwd --record flight.jsonl
python3 environmentalAudio.py render flight.jsonl --clock wall --wav flight.wav
```

Stop with Ctrl+C or specify --seconds. Use --no-play for capture alone. NSTS_NO_AUDIO=1 also disables monitoring. If sounddevice cannot open the default output the recorder and WAV renderer still work. The live observer requires the adjacent discretePanel directory. It listens passively and does not change warning tones.

Use fwd, aft or all. Without an override live mode reads inherited NSTS_STATION and falls back to all. An independent terminal cannot see the wizard's child environment. Subsequent station commands apply automatically. Known opposite-station controls are suppressed. Shared and unlocated actions sound once. The legacy recorder feed excludes scripted operations and some panel controls. The current adapter recognizes individual keys, edgekeys, press, IPL, power, output, mode and switch. Rotary examples require an explicit control event. Unknown lines are retained silently. Main engine pressure and vehicle motion drive the ascent model. OMS, RCS, staging and landing sounds remain disabled.

## Replay and timing

The JSON Lines header embeds the inventory, its SHA-256, engine/schema versions, initial station, sample rate, seed and gains. Each row carries elapsed_ns from the receiver clock. Sequence order breaks ties. TRU1 supplies vehicle_s anchors. The end row sets duration. Raw probe files without an end get one second of trailing audio. Use --save-log to package raw data with the selected settings. The output clock and delay remain render options.

Wall time is the video default. --offset prepends a nonnegative number of seconds of silence. --clock vehicle linearly interpolates actions between truth samples. Equal vehicle times collapse paused operations onto one sample in recorded order. Resets, gaps over two wall seconds and unanchored ends retain wall duration and produce diagnostics. Use wall mode for long pauses. The live monitor keeps normal pitch, discards clicks over 100 ms late and records original observations independently. Output is dual mono in a 48 kHz stereo signed 16-bit PCM WAV. Standard WAV limits one file to just over six hours. Offline replay loads the event list in memory.

See [validation](validation.md), [evidence](research.md) and [implementation plan](PLAN.md).

## Ascent

Engine version 0.3 adds interior main-engine rumble and a lower-frequency liftoff component. Use --ascent mute to remove both. Older 0.2 recordings retain their original mix by default. To hear them with the new ascent model, use the current inventory explicitly with `python3 environmentalAudio.py render old.jsonl --ascent 0 --wav new.wav`. Zero dB is normal gain. The original log stays intact.

The local demos/ascent.wav is a 32-second normal-speed excerpt reconstructed from STS-117 simulation telemetry with no controls. Main engine pressure rises at 4.4 s, liftoff occurs at 10.4 s. demos/ascent-wall.wav uses 53 seconds of original wall timing, including the speed change. Neither file contains actual spacecraft audio or the separate alarm track.

Version 0.4 synthesizes the three main engines independently. SUB1 mission time drives a nominal booster thrust curve. Older captures use first motion under thrust as the ignition reference. The model does not receive actual booster pressure or separation events. OMS and separation sounds remain silent. Version 0.3 logs play through the revised model and will sound different. In demos/engine-failures.wav the center and left engines begin losing pressure near 5 and 10 seconds. The clips are local listening examples reconstructed from simulator data.

## Landing and docking

Version 0.5 adds two independent gain options, --landing and --docking. Both default to 0 dB and accept mute. Structural sounds are shared between stations. Alarm playback remains separate.

* TRU1 doubles 30–32 (counting from zero) supply docking state, cumulative ring contacts and ring position in inches. A failed capture can produce a contact thump alone. Ring motion drives motor noise. Hard mating and release have distinct cues. Hook and latch movements are approximated by state changes.
* Landing requires TRU1 double 33, the weight-on-wheels mask in review/airflow.patch. Bits 0, 1 and 2 correspond to left main, right main and nose. A simulator without this extension remains silent for landing. The initial packet seeds the contact state. Loading a snapshot during rollout can start rolling noise without an impact. Ground speed controls tire scrub and rumble. Contacts shorter than the telemetry interval can be missed.

For scripted listening examples, run the following commands from this directory.

    python3 environmentalAudio.py render fixtures/landing.jsonl --station fwd --wav landing.wav
    python3 environmentalAudio.py render fixtures/docking.jsonl --station aft --wav docking.wav

Landing has main contacts at 2.0 and 2.2 seconds, nose at 6.5. Docking combines contact and capture at 2 seconds, ring retraction from 3.5 to 7 seconds, hard mate at 7 and release at 9.5. Both timelines are compressed for illustration. These are estimates, with no claim to measured cabin levels.

## Airflow

Version 0.7 adds Airflow under Environment → Levels. The same channel is available as --airflow in dB (default 0) or mute. It combines rushing air on ascent, descent and rollout with a low buffet during descent between Mach 2 and 0.65, strongest near Mach 0.9. Cabin ventilation remains on the Cabin slider.

The flight computer sends Mach and dynamic pressure in TRU1 fields 34 and 35 (zero-based). Original 33- and 34-field packets and recordings without air data remain silent on this channel. The receiver also accepts the previous six-slider messages. With the earlier Manager, Airflow stays at its startup setting.

    python3 environmentalAudio.py render fixtures/airflow.jsonl --station fwd --wav airflow.wav

This 31-second scripted demonstration compresses the transition from near vacuum to rollout. Listen for buffet around second 16. Only rushing air and cabin noise remain at second 20, followed by gear contacts at 24, 24.2 and 26. Add --airflow mute for comparison or --landing mute --cabin mute to isolate the aerodynamic sounds. The spectra and levels are estimates.

## Landing gear extension

Version 0.8 includes a subtle vibration on the Landing slider. A transition from all three gears uplocked to in transit on VEH channel 1 starts the effect. The click remains on Controls. The vibration lasts at most six playback seconds and fades early on downlock at accelerated rates. Starting with the gear already moving or down produces no deployment cue. Older recordings keep their embedded inventory, so their default playback remains unchanged.
