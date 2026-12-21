#!/usr/bin/env python3
"""Shuttle environmental sound demonstrations, replay and optional monitoring."""
import argparse
import json
import math
from pathlib import Path
import sys
from live_audio import live, wait_for_start

from audio_events import (DEFAULT_MIX, NS, ROOT, header, read, schedule, stamp)
from audio_output import Monitor, render
from station import STATIONS, initial_station
from synthesis import CLICKS, RATE, Mixer


def db(value):
    if value == 'mute':
        return None
    number = float(value)
    if not -100 <= number <= 24:
        raise argparse.ArgumentTypeError('use -100 to 24 dB or mute')
    return number


def dump(stream, row):
    print(json.dumps(row, allow_nan=False), file=stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('demo', 'render', 'live'):
        p = commands.add_parser(name)
        p.add_argument('--station', choices=STATIONS, help='initial station')
        p.add_argument('--seed', type=int)
        for key in DEFAULT_MIX:
            p.add_argument('--'+key, type=db, default=argparse.SUPPRESS, help='dB or mute')
        if name == 'live':
            p.add_argument('--wait-for-start', action='store_true', help=argparse.SUPPRESS)
            p.add_argument('--parent-stdin', action='store_true', help=argparse.SUPPRESS)
            p.add_argument('--record', required=True, type=Path)
            p.add_argument('--port-base', type=int)
            p.add_argument('--seconds', type=float, default=float('inf'))
            p.add_argument('--no-play', action='store_true')
        else:
            p.add_argument('--wav', required=True, type=Path)
            p.add_argument('--play', action='store_true')
            if name == 'demo':
                p.add_argument('--only', choices=['cabin', *CLICKS])
                p.add_argument('--seconds', type=float)
            else:
                p.add_argument('log', type=Path)
                p.add_argument('--clock', choices=('wall','vehicle'), default='wall')
                p.add_argument('--offset', type=float, default=0, help='delay in seconds')
                p.add_argument('--save-log', type=Path)
    args = parser.parse_args()
    meta = None
    if args.command == 'render':
        if args.wav.resolve() == args.log.resolve():
            parser.error('choose a different WAV path')
        meta, rows = read(args.log)
        if meta and meta['engine']=='0.2' and hasattr(args, 'ascent'):
            # Explicit remix of an old capture with current propulsion models.
            meta = header(meta['seed'], meta['station'], dict(DEFAULT_MIX, **meta['mix']))
    elif args.command == 'demo':
        if args.only:
            duration = args.seconds if args.seconds is not None else (60 if args.only=='cabin' else 1)
            rows = [dict(feed='end', elapsed_ns=round(duration*NS))]
            if args.only != 'cabin':
                rows.insert(0, dict(feed='control', kind=args.only, elapsed_ns=NS//4))
                vars(args).setdefault('cabin', None)
        else:
            if args.seconds is not None:
                parser.error('--seconds requires --only for demo')
            _, rows = read(ROOT/'fixtures/demo.jsonl')
    else:
        from probe import bus
        if args.port_base is None:
            args.port_base = bus.PORT_BASE
        if not 1 <= args.port_base <= 65423 or not args.seconds > 0:
            parser.error('bad port base or duration')
    if (args.command != 'live' and rows and rows[0]['feed'] == 'station'
            and rows[0]['elapsed_ns'] == 0):
        if args.station:
            rows[0]['station'] = args.station
        elif meta is None:
            args.station = rows[0]['station']
    if meta is None:
        meta = header(42, initial_station(args.station or ('fwd' if args.command=='demo' else None)),
                      DEFAULT_MIX.copy())
    if args.station:
        meta['station'] = args.station
    if args.seed is not None:
        meta['seed'] = args.seed
    for key in DEFAULT_MIX:
        if hasattr(args, key):
            meta['mix'][key] = getattr(args, key)
    if args.command == 'live' and args.wait_for_start:
        if not args.parent_stdin:
            parser.error('--wait-for-start requires --parent-stdin')
        station = wait_for_start(args, meta['station'])
        if station is None:
            return
        meta['station'] = station
        meta['mix'].update(getattr(args, 'setup_mix', {}))
    mixer = Mixer(meta['inventory'], meta['seed'], meta['station'], meta['mix'])
    is_live = args.command == 'live'
    monitor = Monitor(not args.no_play if is_live else args.play)
    try:
        if is_live:
            if args.parent_stdin and monitor.stream is None and not args.no_play:
                sys.exit('No playback device. Managed audio observer exiting.')
            live(args, meta, mixer, monitor)
        else:
            offset = getattr(args, 'offset', 0)
            if not math.isfinite(offset) or offset < 0:
                parser.error('offset must be finite and nonnegative')
            # Explicit channel overrides remain in force throughout replay.
            for row in rows:
                if row['feed'] == 'levels':
                    for key in DEFAULT_MIX:
                        if hasattr(args, key):
                            row['mix'].pop(key, None)
            events, total, notes = schedule(rows, getattr(args, 'clock', 'wall'))
            for note in notes:
                print(note, file=sys.stderr)
            if getattr(args, 'save_log', None):
                if args.wav.resolve() == args.save_log.resolve():
                    parser.error('choose separate output paths')
                with args.save_log.open('x', encoding='utf8') as log:
                    dump(log, meta)
                    for i, row in enumerate(rows):
                        dump(log, stamp(row, i))
            render(args.wav, mixer, events, total, monitor, round(offset*RATE))
    finally:
        monitor.close()
    print(f'peak={mixer.peak:.4f} protected samples={mixer.protected} underruns={monitor.underruns}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, OverflowError) as error:
        sys.exit(f'environmentalAudio: {error}')
