"""Estimated interior aerodynamic noise from TRU1 Mach and dynamic pressure."""
import math

import numpy as np


def targets(mach, q_psf, descending):
    """Return nominal rush and buffet RMS in digital full-scale units."""
    if not math.isfinite(mach) or not math.isfinite(q_psf) or mach <= 0 or q_psf <= 1:
        return 0., 0.
    # Suppress weak pad winds. Limit extrapolation beyond typical loads.
    load = math.sqrt(min(1.5, (q_psf-1)/300))
    rush = .033*load*min(1., mach/.2)*(.78+.22*min(1., mach))
    # STS-1 crew report, printed p. 138. The Mach limits are observations
    # of vibration on descent. The sound level and interpolation are estimates.
    buffet = 0.
    if descending and .65 < mach < 2:
        strength = min((mach-.65)/.25, (2-mach)/1.1)
        buffet = .043*load*strength
    return rush, buffet


class Airflow:
    def __init__(self, rate, size, seed):
        self.rate, self.size = rate, size
        self.rng = np.random.default_rng(seed)
        self.level = np.zeros(2)
        self.target = np.zeros(2)
        self.last = None
        self.descending = False
        n = 2*size
        f = np.fft.rfftfreq(n, 1/rate)
        # A broad airframe wash and a separate, more irregular low rumble.
        bands = np.array([(f/(f+125))/(1+(f/830)**2),
                          (f/(f+35))/(1+(f/105)**3)])
        bands[:, -1] = 0
        self.scale = bands*n/(2*np.linalg.norm(bands, axis=1)[:,None])
        self.window = np.sin(np.pi*np.arange(n)/n)
        self.overlap = np.zeros((2,size))
        self.decay = np.exp(-np.arange(1,size+1)/(.085*rate))

    def update(self, row, sample):
        if row['feed'] != 'TRU1' or 'mach' not in row or 'q_psf' not in row:
            self.target.fill(0)
            self.last = None
            self.descending = False
            return
        vehicle = row['vehicle_s']
        height = row.get('wheel_height_ft')
        if self.last is not None:
            prev, old_height, stamp = self.last
            if vehicle < prev or sample-stamp > 2*self.rate:
                self.descending = False
            elif vehicle > prev and height is not None and old_height is not None:
                # Avoid flipping phase on numerical noise in level flight.
                if abs(height-old_height) > (vehicle-prev)*2:
                    self.descending = height < old_height
        self.last = vehicle, height, sample
        self.target[:] = targets(row['mach'], row['q_psf'], self.descending)

    def segment(self, env, a, b, start):
        if b <= a:
            return
        if self.last and start+a-self.last[2] > 2*self.rate:
            self.target.fill(0)
        if self.target.any() or self.level.any():
            env[:,a:b] = (self.target[:,None] +
                          (self.level-self.target)[:,None]*self.decay[:b-a])
            self.level[:] = env[:,b-1]
            self.level[self.level < 1e-7] = 0

    def block(self, events, start, length):
        env = np.zeros((2,length))
        a = 0
        for pos, row in events:
            if row['feed'] in ('TRU1','reset','gap'):
                self.segment(env, a, pos, start)
                self.update(row, start+pos)
                a = pos
        self.segment(env, a, length, start)
        if not env.any():
            self.overlap.fill(0)
            return 0.
        real, imag = self.rng.standard_normal((2,2,self.size+1))
        frame = np.fft.irfft(self.scale*(real+1j*imag))*self.window
        sound = ((self.overlap[:,:length]+frame[:,:length])*env).sum(axis=0)
        self.overlap = frame[:,self.size:]
        return .16*np.tanh(sound/.16)
