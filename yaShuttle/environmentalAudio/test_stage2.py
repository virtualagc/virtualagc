import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np

from audio_events import DEFAULT_MIX, NS, ROOT, adapt, header, read, schedule
from audio_output import Monitor, render
from synthesis import BLOCK, Mixer, RATE


class RendererTests(unittest.TestCase):
    def setUp(self):
        self.meta = header(42, 'fwd', DEFAULT_MIX)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wav = Path(tmp.name)/'test.wav'

    def pcm(self, events, length, delay=0, **mix):
        mixer = Mixer(self.meta['inventory'], 42, 'fwd', dict(DEFAULT_MIX, **mix))
        render(self.wav, mixer, events, length, Monitor(False), delay)
        with wave.open(str(self.wav)) as f:
            self.assertEqual(f.getparams()[:4], (2,2,RATE,length+delay))
            return np.frombuffer(f.readframes(length+delay), '<i2')[::2]

    def test_replay(self):
        for name in ('linux','demo'):
            _, rows = read(ROOT/f'fixtures/{name}.jsonl')
            events, n, _ = schedule(rows)
            a = self.pcm(events,n)
            b = self.pcm(events,n,delay=67)
            self.assertTrue(np.any(a))
            self.assertFalse(np.any(b[:67]))
            np.testing.assert_array_equal(a,b[67:])
            self.assertFalse(np.any(self.pcm(events,n,master=None)))

    def test_clock(self):
        def truth(t,v):
            return dict(feed='TRU1',elapsed_ns=t,vehicle_s=v)
        def key(t):
            return dict(feed='manual',action='keys KB1 EXEC',elapsed_ns=t)
        rows = [truth(0,10),key(NS//2),truth(NS,12),key(NS),key(NS+5),
                truth(2*NS,12),truth(3*NS,0),truth(6*NS,3),dict(feed='end',elapsed_ns=7*NS)]
        events, n, warnings = schedule(rows, 'vehicle')
        self.assertEqual([s for s,e in events if e['feed']=='control'], [RATE,2*RATE,2*RATE])
        self.assertEqual(n,7*RATE)
        self.assertEqual(len(warnings),3)

    def test_variable_rate_sound(self):
        # One wall second per segment. Achieved rates include a pause.
        rows = []
        vehicle = 0
        expected = []
        for i, speed in enumerate((.1, 1, 4, 10, 0, 1)):
            rows.append(dict(feed='TRU1', elapsed_ns=i*NS, vehicle_s=vehicle))
            if speed:
                rows.append(dict(feed='control', elapsed_ns=i*NS+NS//2, kind='keyboard'))
                expected.append(round((vehicle+speed/2)*RATE))
            vehicle += speed
        rows.extend([dict(feed='TRU1', elapsed_ns=6*NS, vehicle_s=vehicle),
                     dict(feed='end', elapsed_ns=6*NS)])
        wall, nw, _ = schedule(rows)
        sim, nv, notes = schedule(rows, 'vehicle')
        self.assertEqual(notes, [])
        wall_keys = [(s,e) for s,e in wall if e['feed']=='control']
        sim_keys = [(s,e) for s,e in sim if e['feed']=='control']
        self.assertEqual(nw, 6*RATE)
        self.assertEqual(nv, round(vehicle*RATE))
        self.assertEqual([s for s,e in sim_keys], expected)
        self.assertEqual([s for s,e in wall_keys], [RATE*i+RATE//2 for i in (0,1,2,3,5)])
        # Clock mapping moves each onset without resampling its transient.
        a = self.pcm(wall,nw,cabin=None)
        b = self.pcm(sim,nv,cabin=None)
        for (x,_), (y,_) in zip(wall_keys, sim_keys):
            np.testing.assert_array_equal(a[x:x+2400], b[y:y+2400])
        # The cabin runs continuously in wall time, including the paused second.
        np.testing.assert_array_equal(self.pcm(wall,nw,controls=None), self.pcm([],nw))

    def test_ascent(self):
        def pc(t, pressures):
            return (round(t*RATE), dict(feed='SUB1', vehicle_s=t if t < 3 else t+127, ssme_pct=pressures))
        def position(t, height, speed):
            return (t*RATE, dict(feed='TRU1', vehicle_s=t if t < 3 else t+127, wheel_height_ft=height,
                                 ground_speed_kt=speed))
        full = [100]*3
        off = [0]*3
        events = [position(0,132,0), pc(0,off), pc(1,full), position(2,133,1),
                  pc(2,full), pc(2.5,full), position(3,120000,900), pc(3,[0,0,100]),
                  pc(4,off), position(5,50000,500)]
        x = self.pcm(events,6*RATE,cabin=None)
        self.assertFalse(x[:RATE].any())
        rms = [np.std(x[t*RATE+RATE//2:(t+1)*RATE]) for t in range(6)]
        self.assertGreater(rms[1], 600)
        self.assertGreater(rms[2], 1.15*rms[1])
        self.assertLess(rms[3], .7*rms[1])
        self.assertLess(rms[5], 2)
        self.assertFalse(self.pcm(events,6*RATE,cabin=None,ascent=None).any())
        np.testing.assert_array_equal(x,self.pcm(events,6*RATE,cabin=None))
        # Pad shutdown without liftoff, telemetry loss, and restore.
        for stop in ([pc(2,off)], [], [(2*RATE,dict(feed='reset'))]):
            out = self.pcm(events[:3]+stop,6*RATE,cabin=None)
            self.assertFalse(out[-RATE//2:].any())
        self.assertFalse(self.pcm([position(0,5000,300),pc(0,off)],RATE,cabin=None).any())

    def test_propulsion(self):
        from ascent import Ascent
        model = Ascent(RATE, BLOCK, 42, {'ssme','srb'})
        def update(t, pressures):
            model.update(dict(feed='SUB1', vehicle_s=t, met_s=t,
                              ssme_pct=pressures), round(t*RATE))
            return model.target.copy()
        full = [100]*3
        self.assertEqual(update(0, full)[3], 0)
        peak = update(21, full)[3]
        self.assertGreater(peak, .99)
        np.testing.assert_allclose(update(60, [0,25,100])[:3], [0,.5,1])
        tail = update(121, [0]*3)[3]
        self.assertTrue(0 < tail < peak/3)
        self.assertEqual(update(127, full)[3], 0)
        self.assertEqual(update(0, full)[3], 0)
        singles = []
        for engine in range(3):
            row = dict(feed='SUB1', vehicle_s=0, met_s=0,
                       ssme_pct=[100 if i == engine else 0 for i in range(3)])
            singles.append(self.pcm([(0,row)],RATE,cabin=None))
        for a,b in zip(singles,singles[1:]):
            self.assertLess(abs(np.corrcoef(a.flatten(), b.flatten())[0,1]), .15)

    def test_airflow(self):
        from airflow import targets
        self.assertEqual(targets(25,0,True), (0.,0.))
        for m in (.45,.65,2.,4.):
            self.assertEqual(targets(m,300,True)[1], 0.)
        for m in (.7,1.1,1.9):
            self.assertTrue(0 < targets(m,300,True)[1] < targets(.9,300,True)[1])
        self.assertGreater(targets(.9,300,False)[0],targets(.9,100,False)[0])
        def row(t,h,q=300):
            return (round(t*RATE),dict(feed='TRU1',vehicle_s=t,
                    wheel_height_ft=h, mach=.9,q_psf=q))
        climb = [row(0,5000),row(.1,5100)]
        descent = [row(0,5100),row(.1,5000)]
        def signal(events, **mix):
            return self.pcm(events, RATE, cabin=None, **mix)
        x = signal(descent)
        self.assertGreater(x[RATE//2:].std(),signal(climb)[RATE//2:].std()*1.25)
        self.assertFalse(signal(descent,airflow=None).any())
        np.testing.assert_array_equal(x,signal(descent))
        self.assertFalse(signal([row(0,5000,0)]).any())
        for stop in ([], [(RATE//2,dict(feed='reset'))], [row(.5,4000,0)]):
            out = self.pcm(descent+stop,4*RATE,cabin=None)
            self.assertFalse(out[-RATE//2:].any())

    def test_levels(self):
        quiet = self.pcm([],RATE)
        original = self.pcm([],RATE,cabin=0)
        self.assertAlmostEqual(20*np.log10(quiet.std()/original.std()),-15,places=2)
        pos = BLOCK-20
        events = [(pos, dict(feed='levels',mix={'cabin':None})),
                  (BLOCK*3, dict(feed='levels',mix={'cabin':0}))]
        x = self.pcm(events,RATE)
        np.testing.assert_array_equal(x[:pos],quiet[:pos])
        self.assertFalse(x[pos+RATE//50:BLOCK*3].any())
        np.testing.assert_array_equal(x[BLOCK*4:],original[BLOCK*4:])
        for key in ('landing','docking'):
            _, rows = read(ROOT/'fixtures'/(key+'.jsonl'))
            events,total,_ = schedule(rows)
            events.insert(0,(0,dict(feed='levels',mix={key:None})))
            self.assertFalse(self.pcm(events,total,cabin=None).any())

    def test_gear_deployment(self):
        def gear(t, word, channel=1):
            return dict(feed='VEH', elapsed_ns=round(t*NS), channel=channel, word=word)
        def run(rows, **mix):
            events, n, _ = schedule(rows+[dict(feed='end',elapsed_ns=8*NS)])
            return self.pcm(events,n,cabin=None,**mix)
        up, down = 0xa800, 0x5400
        rows = [gear(0,up),gear(.3,0x4000,0),gear(1,0)]
        x = run(rows+[gear(2,0),gear(7,down)])
        self.assertFalse(x[:RATE].any())
        self.assertAlmostEqual(x[RATE:7*RATE].std()/32767,.02846,places=4)
        self.assertFalse(x[7*RATE:].any())
        np.testing.assert_array_equal(x,run(rows))
        self.assertFalse(run(rows,landing=None).any())
        self.assertFalse(run([gear(0,down),gear(1,down)]).any())
        self.assertFalse(run([gear(0,0),gear(1,down)]).any())
        for stop in (gear(2,down),dict(feed='reset',elapsed_ns=2*NS)):
            y = run(rows+[stop])
            self.assertTrue(y[RATE:2*RATE].any())
            self.assertFalse(y[2*RATE+RATE//20:].any())

    def test_mechanisms(self):
        def truth(t, mask=0, speed=0, dock=0, count=0, ring=475.75):
            return (round(t*RATE), dict(feed='TRU1', vehicle_s=t, wow=mask,
                    ground_speed_kt=speed, dock=dock, dock_contacts=count, ring_in=ring))
        def sound(rows, **mix):
            return self.pcm(rows, 5*RATE, cabin=None, **mix)
        rows = [truth(0), truth(.5,1), truth(1,1), truth(1.5,3), truth(2,3),
                truth(2.5,7), truth(3,3), truth(3.5,7)]
        x = sound(rows)
        for i in range(4):
            self.assertFalse(x[i*RATE:i*RATE+RATE//2].any())
            self.assertGreater(x[i*RATE+RATE//2:(i+1)*RATE].std(), 200)
        self.assertFalse(sound(rows, landing=None).any())
        self.assertFalse(sound([truth(0,7), truth(1,7)]).any())
        self.assertFalse(sound([truth(0), truth(3,7)]).any())
        self.assertFalse(sound([truth(0), (RATE,dict(feed='reset')), truth(1.2,7)]).any())
        rolling = sound([truth(0,3,180), truth(1,3,0)])
        self.assertGreater(rolling[:RATE].std(), 500)
        self.assertFalse(rolling[2*RATE:].any())
        rows = [truth(0), truth(.5,count=1), truth(1,dock=1,count=1),
                truth(1.5,dock=1,count=1,ring=470), truth(2,dock=2,count=1,ring=460),
                truth(2.1,dock=2,count=1,ring=460), truth(3,count=1,ring=460)]
        x = sound(rows)
        for t in (.5,1,1.5,2,3):
            self.assertGreater(x[int(t*RATE):int((t+.1)*RATE)].std(), 100)
        self.assertFalse(sound(rows,docking=None).any())
        self.assertFalse(sound([truth(0,dock=2),truth(1,dock=2)]).any())

    def test_controls(self):
        key = adapt(dict(feed='manual',action='keys KB1 ENTER'))
        aft = dict(feed='station', station='aft')
        for pos in (BLOCK-1,BLOCK,BLOCK+1):
            x = self.pcm([(pos,key),(pos,aft)],RATE,cabin=None)
            self.assertLessEqual(abs(np.flatnonzero(x)[0]-pos),1)
            self.assertFalse(self.pcm([(pos,aft),(pos,key)],RATE,cabin=None).any())
        change = [(512,aft),(513,dict(feed='station',station='fwd'))]
        baseline = self.pcm([],RATE)
        restored = self.pcm(change,RATE)
        np.testing.assert_array_equal(restored[:512], baseline[:512])
        np.testing.assert_array_equal(restored[13000:], baseline[13000:])
        np.testing.assert_array_equal(self.pcm([(512,aft)],RATE),
                                      self.pcm([(512,aft),(700,aft)],RATE))
        self.assertFalse(self.pcm([(BLOCK,key)],RATE,controls=None,cabin=None).any())

    def test_monitor(self):
        with patch.dict(os.environ, NSTS_NO_AUDIO='1'):
            self.assertIsNone(Monitor(True).stream)
        with patch.dict(os.environ,NSTS_NO_AUDIO='0'), patch.dict('sys.modules') as mods:
            from unittest.mock import MagicMock
            sd = mods['sounddevice'] = MagicMock()
            stream = sd.RawOutputStream.return_value
            stream.write.return_value = True
            monitor = Monitor(True)
            monitor.write(bytes(BLOCK*4))
            monitor.close()
            self.assertEqual(monitor.underruns,1)
            stream.close.assert_called_once()

    def test_hash(self):
        log = self.wav.with_suffix('.jsonl')
        log.write_text(json.dumps(self.meta))
        self.assertEqual(read(log)[0],self.meta)
        self.meta['inventory']['version'] += 1
        log.write_text(json.dumps(self.meta))
        with self.assertRaises(ValueError):
            read(log)
