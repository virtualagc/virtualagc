"""Estimated structure-borne landing and docking cues, driven by TRU1."""
import math
import numpy as np


class Mechanisms:
    def __init__(self, rate, size, seed, enabled):
        self.rate = rate
        self.enabled = enabled
        self.docking = 'dock' in enabled
        self.rng = np.random.default_rng(seed)
        self.tail = np.zeros((2, size + rate//2))
        self.previous = None
        self.last = 0
        self.level = np.zeros(2)
        self.target = np.zeros(2)
        self.t = np.arange(1, size+1)/rate
        self.phase = 0.
        self.history = np.zeros(79)

    def impact(self, pos, hz, gain, spin=0., channel=0):
        if not gain:
            return
        t = np.arange(self.rate//2)/self.rate
        phase = 2*np.pi*hz*t
        x = (np.sin(phase) + .42*np.sin(2.63*phase))*np.exp(-t/.061)
        x += .22*self.rng.standard_normal(len(t))*np.exp(-t/.012)
        if spin:
            # Short filtered tire scrub while the wheel spins up.
            scrub = np.convolve(self.rng.standard_normal(len(t)), np.ones(19), 'same')
            x += .055*spin*scrub*(1-np.exp(-t/.012))*np.exp(-t/.095)
        self.tail[channel,pos:pos+len(t)] += gain*x

    def update(self, row, sample, pos):
        old = self.previous
        if row['feed'] != 'TRU1' or (old and (row['vehicle_s'] < old['vehicle_s']
                or sample-self.last > 2*self.rate)):
            self.previous = old = None
            self.target.fill(0)
            self.tail[:,pos:] = 0
            if row['feed'] != 'TRU1':
                return
        self.previous, self.last = row, sample
        mask = row.get('wow', 0)
        speed = min(1., max(0., row.get('ground_speed_kt', 0.)/200))
        if 'roll' in self.enabled:
            load = .4*bool(mask&1) + .4*bool(mask&2) + .2*bool(mask&4)
            self.target[0] = .042*math.sqrt(speed*load)
        self.target[1] = 0.
        if not old:
            return
        if 'contact' in self.enabled and 'wow' in old:
            new = mask & ~old['wow']
            for bit, hz, peak in ((1,78,.105), (2,91,.105), (4,135,.13)):
                if new & bit:
                    self.impact(pos, hz, peak, speed)
        if not self.docking or 'dock' not in old or 'dock' not in row:
            return
        state = row['dock']
        prior = old['dock']
        if row['dock_contacts'] > old['dock_contacts']:
            self.impact(pos, 98, .062, channel=1)
        if state != prior:
            hz, peak = ((185,.066), (260,.046), (122,.083))[state]
            self.impact(pos, hz, peak, channel=1)
        if row['ring_in'] != old['ring_in']:
            self.target[1] = .016

    def segment(self, out, a, b, sample):
        if b <= a:
            return
        if sample+a-self.last > 2*self.rate:
            self.target.fill(0)
        if not (self.target.any() or self.level.any()):
            return
        t = self.t[:b-a]
        env = self.target[:,None]+(self.level-self.target)[:,None]*np.exp(-t/.045)
        self.level[:] = env[:,-1]
        self.level[self.level < 1e-7] = 0
        if env[0].any():
            noise = np.concatenate((self.history, self.rng.standard_normal(len(t))))
            self.history = noise[-79:].copy()
            out[0,a:b] += env[0]*np.convolve(noise, np.ones(80)/math.sqrt(80), 'valid')
        if env[1].any():
            phase = self.phase + 2*np.pi*315*t
            out[1,a:b] += env[1]*(np.sin(phase)+.35*np.sin(2*phase))
            self.phase = phase[-1] % (2*np.pi)

    def block(self, events, start, length):
        out = np.zeros((2,length))
        a = 0
        for pos, row in events:
            if row['feed'] in ('TRU1','reset','gap'):
                self.segment(out, a, pos, start)
                self.update(row, start+pos, pos)
                a = pos
        self.segment(out, a, length, start)
        out += self.tail[:,:length]
        self.tail[:,:-length] = self.tail[:,length:]
        self.tail[:,-length:] = 0
        return out
