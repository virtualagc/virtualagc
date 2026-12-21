import json
from pathlib import Path
import struct
import unittest

import jsonschema

from probe import decode

HERE = Path(__file__).resolve().parent


class StageOne(unittest.TestCase):
    def test_inventory(self):
        data = json.loads((HERE / 'inventory.json').read_text(encoding='utf8'))
        schema = json.loads((HERE / 'inventory.schema.json').read_text())
        jsonschema.validate(data, schema)
        report = (HERE / 'research.md').read_text(encoding='utf8')
        rows = {item['id']: item for item in data['sounds']}
        self.assertEqual(len(rows), len(data['sounds']))
        for row in rows.values():
            for ref in row['refs']:
                self.assertIn('**' + ref + '**', report)
            if 'F' in row['evidence'].values() or row['model_grade'] == 'F':
                self.assertFalse(row['enabled'])
        for station, bands, total in [
                ('forward', [54,58,55,55,58,53,48,42], 60),
                ('aft', [63,61,55,59,63,57,51,46], 66)]:
            row = rows['cabin.' + station]
            self.assertEqual(row['spectrum']['linear_db_spl'], bands)
            self.assertEqual(row['overall_dba'], total)

    def test_fixture(self):
        rows = list(map(json.loads, (HERE / 'fixtures/linux.jsonl').read_text().splitlines()))
        self.assertEqual({r['feed'] for r in rows}, {'manual','TRU1','SUB1','VEH'})
        times = [r['elapsed_ns'] for r in rows]
        self.assertEqual(times, sorted(times))
        self.assertEqual([r['vehicle_s'] for r in rows if r['feed']=='TRU1'],
                         [r['vehicle_s'] for r in rows if r['feed']=='SUB1'])

    def test_decode(self):
        self.assertIsNone(decode(89, b'panel\tgpc 2'))
        self.assertEqual(decode(89, b'kb1\tkeys KB1 EXEC')['source'], 'kb1')
        self.assertEqual(decode(98, b'TRU1'+struct.pack('>33d', *range(33)))['ground_speed_kt'], 16)
        packet = b'TRU1'+struct.pack('>33d', *([0]*30+[1,2,470]))
        self.assertNotIn('wow', decode(98, packet))
        for mask in range(8):
            r = decode(98, packet+struct.pack('>d',mask))
            self.assertEqual((r['dock'],r['dock_contacts'],r['ring_in'],r['wow']), (1,2,470,mask))
        self.assertNotIn('wow', decode(98, packet+struct.pack('>d',8)))
        for q in (float('nan'),float('inf'),-1.,290.):
            row = decode(98, packet+struct.pack('>3d',3,.9,q))
            self.assertEqual(row['wow'],3)
            self.assertEqual('mach' in row, q == 290.)
            if q == 290.:
                self.assertEqual((row['mach'],row['q_psf']),(.9,290.))
        self.assertEqual(decode(110, b'SUB1'+struct.pack('>38d', *range(38)))['met_s'], 19)
        self.assertNotIn('met_s', decode(110, b'SUB1'+struct.pack('>10d', *range(10))))
        self.assertEqual(decode(110, b'SUB1'+struct.pack('>38d', *range(38)))['ssme_pct'], (7,8,9))
        up = bytes.fromhex('00 04 00 0a 00 01 00 01 a8 00')
        for _ in range(2):  # the probe preserves refreshes
            self.assertEqual(decode(100, up), dict(feed='VEH', channel=1, word=43008))
        for port, packet in [(98,b'TRU1'), (89,b'\xff'), (100,up[:-1]),
                             (110,b'SUB1'+struct.pack('>10d', *([float('nan')]*10))),
                             (98,b'SUB1'+bytes(160)), (110,b'SUB1'+bytes(81))]:
            self.assertIsNone(decode(port, packet))

    def test_station(self):
        from unittest.mock import patch
        from station import initial_station, cabin_levels, control_audible
        with patch.dict('os.environ', NSTS_STATION='aft'):
            self.assertEqual(initial_station(), 'aft')
            self.assertEqual(initial_station('fwd'), 'fwd')
        for value in ('auto', 'both', 'all'):
            self.assertEqual(initial_station(value), 'all')
        for value in ('fwd', 'aft', 'all'):
            self.assertEqual(decode(92, ('station '+value).encode()),
                             dict(feed='station', station=value))
            for source in ('aft', 'fwd', None):
                self.assertEqual(control_audible(value, source),
                                 value == 'all' or source in (None, value))
        for msg in (b'raise aft', b'hands lh', b'station auto', b'station aft extra'):
            self.assertIsNone(decode(92, msg))
        data = json.loads((HERE / 'inventory.json').read_text(encoding='utf8'))
        self.assertTrue(all(r['enabled'] for r in data['sounds'] if r['id'].startswith('cabin.')))
        f, a, both = [cabin_levels(data, s) for s in ('fwd','aft','all')]
        self.assertEqual((f[0], a[0]), (54, 63))
        for x, y, z in zip(f, a, both):
            self.assertAlmostEqual(2*10**(z/10), 10**(x/10)+10**(y/10))
