"""Silent checks for the audio side of the integration."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import probe
import cwaudio
import live_audio
from audio_events import DEFAULT_MIX, header, read, ROOT, schedule
from audio_output import Monitor, render
from synthesis import Mixer


class IntegrationTests(unittest.TestCase):
    def test_feeds(self):
        for offset, side in zip(probe.KEY_PORTS, ('fwd','fwd','aft')):
            self.assertEqual(probe.decode(offset, bytes.fromhex('f9fb'))['location'], side)
            self.assertIsNone(probe.decode(offset, bytes(2)))
        with patch.object(probe, 'ENV_OFFSET', 112):
            self.assertTrue(probe.decode(112,b'mode fwd GPC1 MODE')['soft'])
            self.assertFalse(probe.decode(112,b'monitor mute')['listen'])
            self.assertEqual(probe.decode(112,b'levels 0 -15 0 0 0 0 0')['mix'], DEFAULT_MIX)
            self.assertIsNone(probe.decode(112,b'levels 0 -15 0 mute 0 0')['mix']['ascent'])
            for msg in (b'levels 0', b'levels 0 0 0 7 0 0', b'levels 0 nan 0 0 0 0'):
                self.assertIsNone(probe.decode(112,msg))
            self.assertIsNone(probe.decode(112,b'button unknown'))
            self.assertIsNone(probe.decode(112,b'button xx station'))

    def test_managed_limit(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'flight.jsonl'
            args = SimpleNamespace(record=path, parent_stdin=True, seconds=1, port_base=58200)
            meta = header(42,'fwd',DEFAULT_MIX)
            limit = len(json.dumps(meta))+8192
            events = [dict(feed='station',station='fwd',elapsed_ns=i) for i in range(500)]
            with patch.object(probe,'observe',return_value=events), \
                    patch.object(live_audio,'LOG_LIMIT',limit), \
                    patch.object(live_audio.os,'read',return_value=b''), \
                    patch.object(live_audio.sys,'stdin') as stdin:
                stdin.fileno.return_value = 0
                live_audio.live(args,meta,None,Monitor(False))
            _, rows = read(path)
            self.assertTrue(rows[-1]['capped'])
            self.assertLess(path.stat().st_size, limit)

    def test_alarm_headroom(self):
        # Worst-case aligned peaks for either tone, and for the two panel tones together.
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'mix.wav'
            meta = header(42,'fwd',DEFAULT_MIX)
            mixer = Mixer(meta['inventory'],42,'fwd',DEFAULT_MIX)
            _, rows = read(ROOT/'fixtures/demo.jsonl')
            events,n,_ = schedule(rows)
            render(path,mixer,events,n,Monitor(False))
        peaks = {}
        for name in ('cw','sm','klaxon','siren'):
            tone = cwaudio.LEVEL * np.asarray(cwaudio.loop_samples(name))
            peaks[name] = np.max(abs(tone))
            self.assertLess(mixer.peak + peaks[name], 1)
        self.assertLess(mixer.peak + peaks['cw'] + peaks['sm'], 1)

    def test_no_device_until_release(self):
        import environmentalAudio as cli
        import sys
        from threading import Event, Thread
        waiting = Event()
        proceed = Event()

        def hold(_args, station):
            waiting.set()
            self.assertTrue(proceed.wait(3))
            return station

        argv = ['environmentalAudio.py', 'live', '--station', 'fwd',
                '--parent-stdin', '--wait-for-start', '--record', 'unused.jsonl']
        with patch.object(sys, 'argv', argv), patch.object(cli, 'Monitor') as device, \
                patch.object(cli, 'live') as play, patch.object(cli, 'wait_for_start', hold):
            task = Thread(target=cli.main)
            task.start()
            try:
                self.assertTrue(waiting.wait(3))
                device.assert_not_called()
                play.assert_not_called()
            finally:
                proceed.set()
                task.join(3)
            device.assert_called_once_with(True)
            play.assert_called_once()
            device.return_value.close.assert_called_once()
