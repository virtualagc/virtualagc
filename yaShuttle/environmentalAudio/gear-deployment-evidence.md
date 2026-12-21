# Landing gear deployment on the Shuttle flight deck

## What the crew perceived

The [STS-4 Orbiter Mission Report Supplement, JSC-18553, §5.5, A-37 (PDF 48)](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/JSC-18553%20-%20STS-4%20-%20Orbiter%20Mission%20Report%20-%20Supplement.pdf#page=48) gives a direct account of deployment at about 400 ft. It “could be felt, but not heard.” The same page separately describes transonic buffet peaking near Mach 0.9. These were distinct events.

This is a crew perception report from Columbia, not a measured zero sound pressure level or a survey of every Orbiter. It does not establish the vibration spectrum or identify a particular impact. A text search of 134 locally mirrored mission-report PDFs, including the supplement, found no clear contrary crew description near gear-related terms. OCR and vocabulary limit that search. The quoted sentence was checked against the scanned page.

## Timing and mechanism

| Mission report | Command to downlock |
|---|---:|
| [STS-1 §2.7.6.1](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-1%20Orbiter%20Final%20Mission%20Report.pdf#page=68) | 6 s |
| [STS-2 PDF 67](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-2%20Orbiter%20Mission%20Report.pdf#page=67) | 6 s |
| [STS-3 §2.7.7.1](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-3%20Orbiter%20Mission%20Report.pdf#page=50) | 7 s |
| [STS-4 §2.9.7.1](https://www.ibiblio.org/apollo/Shuttle/Reports/Mission%20Reports/STS-4%20Orbiter%20Mission%20Report.pdf#page=48) | 6 s |

The [Shuttle Crew Operations Manual OI-32, §2.14, pp. 2.14-11–12](https://www.ibiblio.org/apollo/Shuttle/Space%20Shuttle%20Crew%20Operations%20Manual%20OI-32.pdf#page=553) describes hydraulic uplock release, assisted extension and mechanical locking. A backup release is conditional on failure to release within one second. Normal deployment includes a separate nose-gear assist at two seconds. The manual supplies no basis for assigning an audible bang to either.

## Simulation decision

Keep the existing control click separate from the physical movement. The initial recommendation was to leave dedicated deployment audio disabled. See the later listening decision below. The six-second travel in yaGPC2/src/vehdyn.c agrees with the early mission data. VEH channel 1 reports uplock, transit and downlock. An optional vibration proxy could use those transitions if desired. Any level or frequency chosen for it would be a listening estimate. Ground contact and rolling noise remain separate.

## STS-115 video check

The local copy of the [STS-115 cockpit video with crew audio](https://www.youtube.com/watch?v=PAaMuTRGP6k&t=4325s) shows the striped gear indication at approximately 1:12:11.0 and GR-DN at 1:12:17.2. [NASA's entry and landing task listing, D03.07–08](https://ntrs.nasa.gov/api/citations/19930013513/downloads/19930013513.pdf#page=43) identifies these HUD cues. Sampling frames at 10 Hz gives about 6.2 seconds of indicated transit. This measures the displayed interval, not the precise pushbutton time.

The 19-second excerpt used for comparison begins at 1:12:05. Video was resized and the decoded audio saved as FLAC without level changes. Measurements used the original 48 kHz Opus track, left channel, consecutive 100 ms Hann windows, summed FFT bin powers corrected for window energy, then averaged in linear power. Left/right correlation over 1:12:00–1:12:45 exceeds 0.99999.

| Video interval | Below 200 Hz, dBFS | 400–3400 Hz, dBFS |
|---|---:|---:|
| 1:12:05–11 | −42.5 | −20.3 |
| 1:12:11–17.2 | −41.1 | −19.3 |
| 1:12:17.2–23.2 | −40.3 | −18.7 |

Neither band shows a sustained level increase confined to transit. The soundtrack is dominated by speech-band energy with abrupt gaps. It gives no reliable way to attribute an individual transient to release, pyro assist or downlock. Microphone placement, mixing and timing relative to the HUD are unknown. These digital levels cannot establish cabin SPL or prove silence. Retain the STS-4-based recommendation.

[Marschal's A350-900 cabin recording](https://freesound.org/people/Marschal/sounds/787789/) remains a CC0 reference for comparison only.

## Listening decision for version 0.8

The first desktop proxy centered on 46 and 82 Hz was inaudible to the tester. The selected version uses independent 80 and 140 Hz noise bands, irregular modulation, a half-second onset and a 0.65 s fade. Its nominal RMS is 0.02846 of full scale. This is a substitute for felt motion on a fixed desk. There is no modeled hydraulic whine, pyrotechnic report or downlock impact. The control click and runway contacts remain distinct.
