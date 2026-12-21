"""Streaming 48 kHz mixer. No device or simulator dependencies."""
import math
import numpy as np

from ascent import Ascent
from airflow import Airflow
from mechanisms import Mechanisms
from station import STATIONS, cabin_levels, control_audible

RATE = 48000
BLOCK = 2048
# Resonance Hz, decay seconds, peak, smoothing taps. Engineering estimates.
CLICKS = {
    'keyboard': (1800, .005, .17, 4),
    'edgekey': (2350, .004, .13, 3),
    'button': (1120, .008, .18, 6),
    'switch': (880, .010, .20, 7),
    'rotary': (1450, .003, .12, 5),
}


def gain(db):
    return 0.0 if db is None else 10 ** (db / 20)


class Mixer:
    def __init__(self, inventory, seed, station, mix):
        self.station = station
        self.enabled = {r['id'] for r in inventory['sounds'] if r['enabled']}
        self.mix = {k: gain(v) for k, v in mix.items()}
        self.ramps = {}
        streams = np.random.SeedSequence(seed).spawn(1 + len(CLICKS))
        self.ascent = Ascent(RATE, BLOCK, np.random.SeedSequence(seed, spawn_key=(100,)), self.enabled)
        self.mechanisms = Mechanisms(RATE, BLOCK, np.random.SeedSequence(seed, spawn_key=(101,)),
                                     self.enabled)
        self.airflow = Airflow(RATE, BLOCK, np.random.SeedSequence(seed, spawn_key=(102,)))
        self.noise = np.random.default_rng(streams[0])
        self.random = {k: np.random.default_rng(s) for k, s in zip(CLICKS, streams[1:])}
        # Common random coefficients keep the sound correlated across a move.
        # Sine window advances half a frame, so overlapping powers sum to one.
        n = 2 * BLOCK
        self.window = np.sin(np.arange(n) * np.pi / n)
        self.scale = np.zeros((len(STATIONS), BLOCK + 1))
        freq = np.fft.rfftfreq(n, 1/RATE)
        edges = 1000 * 2.0 ** np.arange(-4.5, 4, 1)
        for i, name in enumerate(STATIONS):
            for lo, hi, level in zip(edges, edges[1:], cabin_levels(inventory, name)):
                band = (freq >= lo) & (freq < hi)
                # Each complex Gaussian bin contributes 4/N^2 expected power.
                self.scale[i, band] = gain(level - 96) * n / (2 * np.sqrt(band.sum()))
        self.overlap = np.zeros((len(STATIONS), BLOCK))
        self._noise_block()
        self.weights = np.eye(len(STATIONS))[STATIONS.index(station)]
        self.remaining = 0
        self.tail = np.zeros(4 * BLOCK)
        self.protected = 0
        self.peak = 0.0

    def _noise_block(self):
        real, imag = self.noise.standard_normal((2, BLOCK+1))
        frame = np.fft.irfft(self.scale * (real + 1j*imag)) * self.window
        out = self.overlap + frame[:, :BLOCK]
        self.overlap = frame[:, BLOCK:]
        return out

    def _ambient(self, noise, out, start, stop):
        if stop <= start:
            return
        count = min(stop-start, self.remaining)
        if count:
            target = np.eye(len(STATIONS))[STATIONS.index(self.station)]
            step = (target-self.weights) / self.remaining
            w = self.weights[:, None] + step[:, None] * np.arange(1, count+1)
            out[start:start+count] = (w * noise[:, start:start+count]).sum(axis=0)
            self.weights = w[:, -1].copy()
            self.remaining -= count
            start += count
        out[start:stop] = (self.weights[:, None] * noise[:, start:stop]).sum(axis=0)

    def _click(self, kind, pos, soft):
        hz, decay, peak, taps = CLICKS[kind]
        rng = self.random[kind]
        t = np.arange(int(RATE * decay * 8)) / RATE
        impact = np.convolve(rng.standard_normal(t.size), np.ones(taps)/math.sqrt(taps), 'same')
        tone = np.sin(2*np.pi*hz*rng.uniform(.96, 1.04)*t)
        x = (impact + .7*tone) * np.exp(-t/decay)
        x *= np.minimum(1, (t+1/RATE)/.0003)
        self.tail[pos:pos+len(t)] += x * (peak / np.max(np.abs(x))) * (.5 if soft else 1)

    def _gains(self, events, length):
        """Ramp changed channels over 20 ms, including across block boundaries."""
        changes = {}
        for pos, row in events:
            if row['feed'] == 'levels':
                for key, db in row['mix'].items():
                    if key in self.mix and (db is None or -100 <= db <= 24):
                        changes.setdefault(key, []).append((pos, gain(db)))
        gains = self.mix.copy()
        for key in changes.keys() | self.ramps.keys():
            curve = np.empty(length)
            value = self.mix[key]
            target, left = self.ramps.pop(key, (value, 0))
            a = 0
            for b, new in changes.get(key, []) + [(length, None)]:
                n = min(left, b-a)
                if n:
                    curve[a:a+n] = value + (target-value)*np.arange(1,n+1)/left
                    left -= n
                    value = curve[a+n-1] if left else target
                curve[a+n:b] = value
                if new is not None and new != target:
                    target, left = new, RATE//50
                a = b
            if left:
                self.ramps[key] = target, left
            self.mix[key] = value
            gains[key] = curve
        return gains

    def block(self, events, start, length, total=None):
        noise = self._noise_block()
        ambient = np.empty(BLOCK)
        cursor = 0
        for pos, event in events:
            if event['feed'] == 'station' and event['station'] != self.station:
                self._ambient(noise, ambient, cursor, pos)
                cursor = pos
                self.station = event['station']
                self.remaining = RATE // 4
            elif event['feed'] == 'control':
                kind = event['kind']
                if ('control.' + kind in self.enabled and
                        control_audible(self.station, event.get('location'))):
                    self._click(kind, pos, event.get('soft', False))
        self._ambient(noise, ambient, cursor, BLOCK)
        levels = self._gains(events, length)
        x = ambient[:length] * levels['cabin'] + self.tail[:length] * levels['controls']
        if 'landing' in levels or 'docking' in levels:
            landing, docking = self.mechanisms.block(events, start, length)
            x += landing*levels.get('landing', 0.) + docking*levels.get('docking', 0.)
        if 'airflow' in levels and 'airflow' in self.enabled:
            x += self.airflow.block(events, start, length)*levels['airflow']
        if 'ascent' in levels:
            x += self.ascent.block(events, start, length)*levels['ascent']
        self.tail[:-BLOCK] = self.tail[BLOCK:]
        self.tail[-BLOCK:] = 0
        index = start + np.arange(length)
        fade = np.minimum(1., index / 480)
        if total is not None:
            fade = np.minimum(fade, (total-1-index)/480)
        x *= fade * levels['master']
        self.peak = max(self.peak, float(np.max(np.abs(x))))
        self.protected += int(np.count_nonzero(np.abs(x) > .98))
        pcm = np.rint(np.clip(x, -.98, .98)*32767).astype('<i2')
        return np.repeat(pcm, 2).tobytes()
