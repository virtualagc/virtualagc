"""Bounded monitor and log queues. Only the receiver owns multicast sockets."""
import json
import queue
import os
import sys
import threading
import time

from audio_events import NS, adapt, stamp
from synthesis import BLOCK, RATE


LOG_LIMIT = 32 * 1024 * 1024


def wait_for_start(args, station):
    """Remember setup choices without opening an audio device or a replay file."""
    from probe import observe
    ready = threading.Event()
    command = []

    def read_command():
        try:
            command.append(os.read(sys.stdin.fileno(), 1))
        finally:
            ready.set()

    threading.Thread(target=read_command, daemon=True).start()
    args.listening = True
    for row in observe(args.port_base, float('inf'), station, ready, setup=True):
        if row['feed'] == 'station':
            station = row['station']
        elif row['feed'] == 'levels':
            args.setup_mix = row['mix']
        elif row['feed'] == 'monitor':
            args.listening = row['listen']
    # A closed pipe means the user quit while arranging the windows.
    return station if command == [b'G'] else None


def live(args, meta, mixer, monitor):
    from probe import observe
    pending = queue.Queue(256)
    records = queue.Queue(4096)
    done = threading.Event()
    received = threading.Event()
    capped = threading.Event()
    errors = []
    drops = lost = 0
    latest = meta['station']
    listening = getattr(args, "listening", True)

    def writer():
        try:
            with args.record.open('x', encoding='utf8') as log:
                print(json.dumps(meta), file=log, flush=True)
                seq = 0
                previous = None
                last = 0
                while not received.is_set() or not records.empty():
                    try:
                        row = records.get(timeout=.1)
                    except queue.Empty:
                        continue
                    t = row['elapsed_ns']
                    if row['feed'] == 'TRU1':
                        if previous and (row['vehicle_s'] < previous['vehicle_s']
                                         or t-previous['elapsed_ns'] > 2*NS):
                            marker = 'reset' if row['vehicle_s'] < previous['vehicle_s'] else 'gap'
                            print(json.dumps(stamp(dict(feed=marker, elapsed_ns=t), seq)), file=log)
                            seq += 1
                        previous = row
                    print(json.dumps(stamp(row, seq), allow_nan=False), file=log)
                    seq += 1
                    if args.parent_stdin and log.tell() >= LOG_LIMIT - 4096:
                        print(json.dumps(stamp(dict(feed='end', elapsed_ns=t,
                                                   dropped=lost, capped=True), seq)), file=log)
                        capped.set()
                        print('Managed replay log reached 32 MiB. Monitoring continues.')
                        return
                    if t-last >= NS:
                        log.flush()
                        last = t
        except Exception as exc:
            errors.append(exc)
            done.set()

    def capture():
        nonlocal drops, lost, latest, listening
        try:
            origin = None
            for row in observe(args.port_base, args.seconds, meta['station'], done):
                if origin is None:
                    origin = time.monotonic_ns()
                if row['feed'] == 'monitor':
                    listening = row['listen']
                    continue
                if not capped.is_set():
                    try:
                        records.put_nowait(row)
                    except queue.Full:
                        lost += 1
                event = adapt(row)
                if event['feed'] == 'station':
                    latest = event['station']
                if monitor.stream is not None and event['feed'] in ('station','control','levels','VEH','TRU1','SUB1'):
                    try:
                        pending.put_nowait((origin+row['elapsed_ns'], event))
                    except queue.Full:
                        drops += 1
            if origin is not None and not errors and not capped.is_set():
                records.put(dict(feed='end', elapsed_ns=time.monotonic_ns()-origin,
                                 dropped=lost), timeout=1)
        except Exception as exc:
            errors.append(exc)
        finally:
            received.set()
            done.set()

    def parent_watch():
        # Only the launcher owns the write end. EOF covers normal and abrupt exit.
        try:
            os.read(sys.stdin.fileno(), 1)
        finally:
            done.set()

    if args.parent_stdin:
        threading.Thread(target=parent_watch, daemon=True).start()
    workers = [threading.Thread(target=f) for f in (writer, capture)]
    for worker in workers:
        worker.start()
    start = stale = 0
    period = BLOCK * NS // RATE
    try:
        while not done.is_set():
            if monitor.stream is None:
                done.wait(.1)
                continue
            block = []
            now = time.monotonic_ns()
            while not pending.empty():
                when, event = pending.get_nowait()
                if now-when > 100_000_000 and event['feed']=='control':
                    stale += 1
                    continue
                pos = max(0, min(BLOCK-1, (when-now+period)*RATE//NS))
                block.append((pos, event))
            if latest != mixer.station or block:
                block.append((BLOCK-1, dict(feed='station', station=latest)))
            pcm = mixer.block(block, start, BLOCK)
            monitor.write(pcm if listening else bytes(len(pcm)))
            start += BLOCK
            if args.parent_stdin and monitor.stream is None:
                break
    except KeyboardInterrupt:
        pass
    finally:
        done.set()
        for worker in reversed(workers):
            worker.join()
    if errors:
        raise errors[0]
    print(f'monitor queue drops={drops} stale clicks={stale} log drops={lost}')
