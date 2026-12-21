"""Event adapters and portable, self-contained JSON Lines logs."""
import bisect
import hashlib
import json
import math
from pathlib import Path

from station import STATIONS
from synthesis import CLICKS, RATE

ROOT = Path(__file__).resolve().parent
NS = 1_000_000_000
ENGINE = '0.8'
DEFAULT_MIX = dict(master=0, cabin=-15, controls=0, ascent=0, landing=0, docking=0, airflow=0)


def digest(inventory):
    raw = json.dumps(inventory, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


def header(seed, station, mix):
    inv = json.loads((ROOT/'inventory.json').read_text(encoding='utf8'))
    return dict(feed='header', schema=1, engine=ENGINE, rate=RATE, seed=seed,
                profile='STS-1 nominal proxy', station=station, mix=mix,
                inventory=inv, sha256=digest(inv))


def adapt(row):
    event = dict(row)
    feed = row['feed']
    if feed == 'station' and row['station'] not in STATIONS:
        raise ValueError('bad station')
    if feed == 'control' and (row['kind'] not in CLICKS or
                              row.get('location') not in ('fwd', 'aft', None)):
        raise ValueError('bad control')
    if feed == 'manual':
        words = row['action'].lower().split()
        if not words:
            return event
        op = words[0]
        kind = {'keys':'keyboard', 'edgekey':'edgekey', 'press':'button',
                'ipl':'button', 'switch':'switch', 'power':'switch',
                'output':'switch', 'mode':'switch'}.get(op)
        if kind and (len(words) > 1 or op == 'ipl'):
            where = None
            if op in ('keys', 'edgekey'):
                unit = words[1]
                if unit in ('kb3', 'afd1', 'crt4'):
                    where = 'aft'
                elif unit in ('kb1','kb2','crt1','crt2','crt3','cdr1','cdr2',
                              'plt1','plt2','mfd1','mfd2'):
                    where = 'fwd'
            elif op in ('mode','power','output','ipl'):
                where = 'fwd'
            event.update(feed='control', kind=kind, location=where, soft=op=='mode')
    return event


def stamp(row, sequence):
    return dict(row, seq=sequence, source=row.get('source', row['feed']),
                event_id=sequence, type=row['feed'],
                quality='anchor' if 'vehicle_s' in row else 'wall')


def read(path):
    with open(path, encoding='utf-8-sig') as f:
        rows = [json.loads(line) for line in f if line.strip()]
    meta = None
    if rows and rows[0]['feed'] == 'header':
        meta = rows.pop(0)
        if (meta['schema'] != 1 or meta['rate'] != RATE or meta['engine'] not in ('0.2', '0.3', '0.4', '0.5', '0.6', '0.7', ENGINE)
                or digest(meta['inventory']) != meta['sha256']):
            raise ValueError('unsupported log version or changed inventory')
    last = 0
    for i, row in enumerate(rows):
        t = row['elapsed_ns']
        if not isinstance(t, int) or t < last or not math.isfinite(row.get('vehicle_s', 0)):
            raise ValueError(f'invalid timestamp at event {i}')
        if row['feed'] == 'end' and i != len(rows)-1:
            raise ValueError('end must be last')
        last = t
    if not rows or rows[-1]['feed'] != 'end':
        rows.append(dict(feed='end', elapsed_ns=last+NS))
    return meta, rows


def schedule(rows, clock='wall'):
    """Keep wall intervals outside usable truth pairs, including restores."""
    times, mapped, notes = [], [], []
    if clock == 'vehicle':
        previous = None
        for row in rows:
            if row['feed'] in ('reset','gap'):
                previous = None
            if row['feed'] != 'TRU1':
                continue
            t, v = row['elapsed_ns'], row['vehicle_s']
            if not times:
                mapped.append(t)
            else:
                dt = t-times[-1]
                if previous is None or v < previous or dt > 2*NS or dt == 0:
                    notes.append(f'gap/reset at {t} ns, using wall interval')
                    mapped.append(mapped[-1]+dt)
                else:
                    mapped.append(mapped[-1]+round((v-previous)*NS))
            times.append(t)
            previous = v
        if not times or times[0] or times[-1] < rows[-1]['elapsed_ns']:
            notes.append('unanchored time retained at wall rate')
    events = []
    for row in rows:
        t = row['elapsed_ns']
        i = bisect.bisect_right(times, t)
        if i == len(times) and i:
            t = mapped[-1]+t-times[-1]
        elif i:
            t = mapped[i-1]+round((mapped[i]-mapped[i-1])*(t-times[i-1])/(times[i]-times[i-1]))
        sample = (t*RATE+NS//2)//NS
        if row['feed'] == 'end':
            return events, sample, notes
        event = adapt(row)
        if event['feed'] in ('station','control','levels','VEH','SUB1','TRU1','reset','gap'):
            events.append((sample,event))
    raise ValueError('missing end')
