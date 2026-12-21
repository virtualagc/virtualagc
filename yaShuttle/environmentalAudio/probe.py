"""Observe Shuttle audio candidates. Prints raw observations, never commands."""
import argparse
import json
import math
from pathlib import Path
import selectors
import socket
import struct
import sys
import time
from contextlib import ExitStack

from station import STATIONS, initial_station

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'discretePanel'))
import discretes as bus
import crewscript


KEYS = {v: k for k, v in crewscript.SCAN.items()}
KEY_PORTS = tuple(crewscript.KEYBOARD_OFFSET+n for n in (1, 2, 3))
ENV_OFFSET = getattr(crewscript, 'ENV_AUDIO_OFFSET', None)


def decode(offset, data):
    if offset in KEY_PORTS and len(data) == 2:
        name = KEYS.get(int.from_bytes(data, 'big'))
        if name:
            unit = offset-crewscript.KEYBOARD_OFFSET
            return dict(feed='control', kind='keyboard', source=f'kb{unit}',
                        location='aft' if unit == 3 else 'fwd', key=name)
        return None
    if ENV_OFFSET is not None and offset == ENV_OFFSET:
        if data in (b'monitor mute', b'monitor listen'):
            return dict(feed='monitor', listen=data == b'monitor listen')
        if data.startswith(b'levels '):
            keys = ('master', 'cabin', 'controls', 'ascent', 'landing', 'docking', 'airflow')
            values = data.split()[1:]
            if len(values) not in (6, 7):
                return None
            try:
                levels = {k: None if v == b'mute' else int(v) for k,v in zip(keys,values)}
            except ValueError:
                return None
            if all(v is None or -40 <= v <= 6 for v in levels.values()):
                return dict(feed='levels', mix=levels)
            return None
        fields = data.decode('utf8', errors='replace').split(maxsplit=2)
        if len(fields) != 3 or fields[1] not in ('fwd','aft'):
            return None
        kind, location, source = fields
        if kind in ('mode', 'button', 'switch', 'edgekey', 'rotary'):
            return dict(feed='control', kind='switch' if kind=='mode' else kind,
                        soft=kind=='mode', source=source, location=location)
        return None
    if offset == crewscript.CONTROL_OFFSET:
        words = data.decode('utf8', errors='replace').split()
        if len(words) == 2 and words[0] == 'station' and words[1] in STATIONS:
            return dict(feed='station', station=words[1])
        return None
    if offset == crewscript.RECORD_OFFSET:
        try:
            source, action = data.decode().strip().split('\t', 1)
        except ValueError:
            return None
        if not source or not action or action.startswith('gpc '):
            return None
        return dict(feed='manual', source=source, action=action)
    if offset == 100:
        if (len(data) != 10 or data[:5] != b'\0\4\0\x0a\0'
                or data[5] > 1 or data[6:8] != b'\0\1'):
            return None
        return dict(feed='VEH', channel=data[5], word=int.from_bytes(data[8:], 'big'))
    if offset not in (98, 110):
        return None
    magic, count = (b'TRU1', 17) if offset == 98 else (b'SUB1', 10)
    if data[:4] != magic or len(data) < 4+8*count or (len(data)-4) % 8:
        return None
    v = struct.unpack_from(f'>{count}d', data, 4)
    if not all(map(math.isfinite, v)):
        return None
    if offset == 98:
        row = dict(feed='TRU1', vehicle_s=v[0], wheel_height_ft=v[15],
                   ground_speed_kt=v[16])
        if len(data) >= 4+33*8:
            state, contacts, ring = struct.unpack_from('>3d', data, 4+30*8)
            if (state in (0,1,2) and contacts.is_integer() and contacts >= 0
                    and math.isfinite(ring)):
                row.update(dock=int(state), dock_contacts=int(contacts), ring_in=ring)
        if len(data) >= 4+34*8:
            mask, = struct.unpack_from('>d', data, 4+33*8)
            if mask in range(8):
                row['wow'] = int(mask)
        if len(data) >= 4+36*8:
            mach, q = struct.unpack_from('>2d', data, 4+34*8)
            if all(math.isfinite(x) and x >= 0 for x in (mach, q)):
                row.update(mach=mach, q_psf=q)
        return row
    row = dict(feed='SUB1', vehicle_s=v[0], oms_pct=v[1:3], ssme_pct=v[7:10])
    if len(data) >= 4+20*8:
        met, = struct.unpack_from('>d', data, 4+19*8)
        if math.isfinite(met) and met >= 0:
            row['met_s'] = met
    return row


def observe(base, seconds, station=None, stop=None, *, setup=False):
    with ExitStack() as stack:
        selector = stack.enter_context(selectors.DefaultSelector())
        # Choose one control source per run. Older sessions only announce manual actions.
        import os
        enhanced = ENV_OFFSET is not None and os.environ.get('NSTS_ENV_AUDIO') == '1'
        controls = (*KEY_PORTS, ENV_OFFSET) if enhanced else (crewscript.RECORD_OFFSET,)
        offsets = (*controls, crewscript.CONTROL_OFFSET, 98, 100, 110)
        if setup:
            offsets = (crewscript.CONTROL_OFFSET,) + ((ENV_OFFSET,) if enhanced else ())
        for offset in offsets:
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            bus.share_port(sock)
            sock.bind(('', base + offset))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(bus.GROUP) + socket.inet_aton(bus.IFACE))
            sock.setblocking(False)
            selector.register(sock, selectors.EVENT_READ, offset)
        start = time.monotonic_ns()
        yield dict(elapsed_ns=0, feed='station', station=initial_station(station))
        while stop is None or not stop.is_set():
            remaining = seconds - (time.monotonic_ns() - start) / 1e9
            if remaining <= 0:
                break
            for key, _ in selector.select(min(remaining, 0.025 if setup else 0.5)):
                try:
                    data = key.fileobj.recv(65535)
                except BlockingIOError:
                    continue
                elapsed = time.monotonic_ns() - start
                event = decode(key.data, data)
                if event:
                    yield dict(elapsed_ns=elapsed, **event)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port-base', type=int, default=bus.PORT_BASE)
    parser.add_argument('--seconds', type=float, default=10)
    parser.add_argument('--station', choices=STATIONS, help='initial station (default NSTS_STATION or all)')
    args = parser.parse_args()
    if not (1 <= args.port_base <= 65423 and 0 < args.seconds < math.inf):
        parser.error('Expected base 1..65423 and a positive finite duration')
    for event in observe(args.port_base, args.seconds, args.station):
        print(json.dumps(event), flush=True)
