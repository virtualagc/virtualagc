"""Interior ascent noise estimates driven by vehicle telemetry, in 48 kHz blocks."""
import math
import numpy as np


# Approximate yaGPC2 vehdyn.c SRB_T, seconds from ignition and Mlbf.
SRB_TIME = (0, .3, 7, 21, 30, 40, 52, 60, 77, 90, 100, 110, 114, 117, 121, 125, 127)
SRB_THRUST = (0, 3.132, 3.251, 3.312, 2.925, 2.618, 2.363, 2.447, 2.576,
              2.207, 1.98, 1.652, 1.033, .537, .2, .049, 0)


class Ascent:
    def __init__(self, rate, size, seed, enabled):
        self.rate = rate
        self.size = size
        self.main = 'ssme' in enabled
        self.boosters = 'srb' in enabled
        self.rng = np.random.default_rng(seed)
        self.level = np.zeros(4)
        self.target = np.zeros(4)
        self.overlap = np.zeros((4, size))
        self.reset()
        # Smooth broadband spectra with a broad low-frequency structural peak.
        # RMS is relative to digital full scale, not a cabin SPL calibration.
        n = 2 * size
        f = np.fft.rfftfreq(n, 1/rate)
        shapes = []
        for highpass, knee, center, width, rms in (
                (45, 850, 155, 65, .038),  # center
                (45, 750, 128, 60, .038),  # left
                (45, 960, 190, 75, .038),  # right
                (28, 470, 82, 37, .085)):
            band = (f**2 / (f**2+highpass**2)) / (1+(f/knee)**2)
            band *= 1 + np.exp(-.5*((f-center)/width)**2)
            # Keep a low structural rumble and a quieter broadband component
            # that survives playback on speakers with poor bass response.
            band += .075*(f/500)**2/(1+(f/500)**2)/(1+(f/2300)**2)
            band[-1] = 0
            shapes.append(band * (n*rms / (2*np.linalg.norm(band))))
        self.scales = np.array(shapes)
        self.window = np.sin(np.arange(n)*np.pi/n)
        self.t = np.arange(1, size+1)/rate

    def reset(self):
        self.pc = (0.,)*3
        self.met = self.ignition = None
        self.height = self.speed = None
        self.last = {}
        self.target[:] = 0

    def update(self, row, sample):
        feed = row['feed']
        if feed in ('reset', 'gap'):
            self.reset()
            return
        vehicle = row['vehicle_s']
        if feed in self.last and vehicle < self.last[feed][0]:
            self.reset()
        self.last[feed] = vehicle, sample
        if feed == 'SUB1':
            pressures = row.get('ssme_pct', ())
            if len(pressures) == 3 and all(math.isfinite(p) for p in pressures):
                self.pc = tuple(max(0., min(110., p))/100 for p in pressures)
            self.met = row.get('met_s')
        elif feed == 'TRU1':
            self.height = row.get('wheel_height_ft')
            self.speed = row.get('ground_speed_kt')
        height = max(0., self.height or 0.)
        attenuation = .58 + .42*math.exp(-height/130000)
        if self.main:
            for i, pc in enumerate(self.pc):
                self.target[i] = math.sqrt(pc)*attenuation

        # Require a powered launch to distinguish orbital MET epochs. For
        # older captures latch first motion and advance on vehicle time.
        if self.ignition is None and max(self.pc) > .05:
            if self.met is not None and 0 < self.met < 127:
                self.ignition = vehicle - self.met
            elif (self.met is None and self.height is not None and height < 110000
                  and self.speed is not None and self.speed > .02):
                self.ignition = vehicle
        if self.boosters and self.ignition is not None and sample-self.last['SUB1'][1] <= 2*self.rate:
            age = self.met if self.met is not None else vehicle - self.ignition
            thrust = np.interp(age, SRB_TIME, SRB_THRUST) if 0 < age < 127 else 0.
            self.target[3] = math.sqrt(thrust/3.312)*math.exp(-height/100000)

    def envelope(self, out, a, b, start):
        if b <= a:
            return
        if 'SUB1' in self.last and start+a-self.last['SUB1'][1] > 2*self.rate:
            self.target[:] = 0
            self.pc = (0.,)*3
        for i in range(4):
            tau = (.065 if i < 3 else .035) if self.target[i] > self.level[i] else .15
            out[i,a:b] = self.target[i]+(self.level[i]-self.target[i])*np.exp(-self.t[:b-a]/tau)
            self.level[i] = out[i,b-1]
            if self.level[i] < 1e-6 and not self.target[i]:
                self.level[i] = 0.

    def block(self, events, start, length):
        env = np.empty((4,length))
        a = 0
        for pos, row in events:
            if row['feed'] in ('TRU1','SUB1','reset','gap'):
                self.envelope(env,a,pos,start)
                self.update(row,start+pos)
                a = pos
        self.envelope(env,a,length,start)
        if not env.any():
            self.overlap.fill(0)
            return 0.
        real, imag = self.rng.standard_normal((2,4,self.size+1))
        frame = np.fft.irfft(self.scales*(real+1j*imag))*self.window
        sound = ((self.overlap[:,:length]+frame[:,:length])*env).sum(axis=0)
        self.overlap = frame[:,self.size:]
        # Reserve room for the separate warning player when both engines and
        # boosters are loud. Only the ascent contribution is compressed.
        return .19*np.tanh(sound/.19)
