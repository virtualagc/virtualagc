"""PCM sinks. Import device bindings only when monitoring is requested."""
import os
import sys
import wave

from synthesis import RATE, BLOCK


class Monitor:
    def __init__(self, enabled):
        self.stream = None
        self.underruns = 0
        if enabled and os.environ.get('NSTS_NO_AUDIO') != '1':
            try:
                import sounddevice as sd
                self.stream = sd.RawOutputStream(samplerate=RATE, channels=2,
                                                 dtype='int16', blocksize=BLOCK)
                self.stream.start()
            except Exception as exc:
                self.failed(exc)

    def failed(self, exc):
        print(f'Playback unavailable: {exc}', file=sys.stderr)
        self.close()

    def write(self, pcm):
        if self.stream is not None:
            try:
                self.underruns += int(self.stream.write(pcm))
            except Exception as exc:
                self.failed(exc)

    def close(self):
        if self.stream is not None:
            stream, self.stream = self.stream, None
            try:
                stream.stop()
                stream.close()
            except Exception as exc:
                print(f'Device close failed: {exc}', file=sys.stderr)


def render(path, mixer, events, total, monitor, delay=0):
    if total <= 0 or (total+delay)*4 > 2**32-45:
        raise ValueError('duration outside PCM WAV limits')
    i = 0
    with wave.open(str(path), 'wb') as out:
        out.setparams((2, 2, RATE, total+delay, 'NONE', 'PCM'))
        for skip in range(0, delay, BLOCK):
            silence = bytes(4*min(BLOCK, delay-skip))
            out.writeframesraw(silence)
            monitor.write(silence)
        for start in range(0, total, BLOCK):
            length = min(BLOCK, total-start)
            block = []
            while i < len(events) and events[i][0] < start+length:
                sample, event = events[i]
                block.append((sample-start, event))
                i += 1
            pcm = mixer.block(block, start, length, total)
            out.writeframesraw(pcm)
            monitor.write(pcm)
