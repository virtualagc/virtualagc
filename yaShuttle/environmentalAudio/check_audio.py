"""Measure octave powers from generated minute-long PCM files using 1 s FFTs."""
from pathlib import Path
import json
import wave
import numpy as np
from station import STATIONS, cabin_levels

ROOT = Path(__file__).resolve().parent


def measure(path):
    with wave.open(str(path), 'rb') as f:
        assert f.getparams()[:4] == (2, 2, 48000, 60*48000)
        power = np.zeros(24001)
        window = np.hanning(48000)
        norm = 2 / (60 * 48000 * np.sum(window**2))
        for _ in range(60):
            samples = np.frombuffer(f.readframes(48000), '<i2').reshape(-1, 2)
            assert np.array_equal(samples[:,0], samples[:,1])
            spectrum = np.fft.rfft(samples[:,0]/32767 * window)
            power += abs(spectrum)**2 * norm
    edges = np.ceil(1000*np.sqrt(2.)**np.arange(-9, 8, 2)).astype(int)
    return 96 + 10*np.log10([power[a:b].sum() for a,b in zip(edges,edges[1:])])



if __name__ == '__main__':
    inventory = json.loads((ROOT/'inventory.json').read_text(encoding='utf8'))
    for station in STATIONS:
        result = measure(ROOT/'demos'/f'cabin-{station}.wav')
        err = abs(result-cabin_levels(inventory,station)).max()
        print(station, result.round(2), 'max error', round(err,3))
        if err > 2:
            raise SystemExit('exceeds 2 dB tolerance')
