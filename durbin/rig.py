"""Durbin as one device: stereo pairs of one exposure and inertial samples, on one clock.

Everything a consumer would otherwise have to get right is here, once: the trigger
stream asked for and kept (`durbin.link`), the devices read in a process of their own
(`durbin.feed`), each frame placed on its own exposure (`durbin.stereo`), a lock that
cannot be made asked for again, a camera that left the bus relocked alone, and the
inertial samples handed over in order, never a time that does not advance. Every time is
the controller's clock, in microseconds: a pair's is its left strobe, a sample's is
the inertial unit's own timestamp carried onto that clock.

`poll()` returns Pair (from `durbin.stereo`), Sample and Notice objects in the order
they became known. A caller that also wants the raw records and frames, as the
check does, passes `on_item`.
"""
from dataclasses import dataclass

from durbin.stereo import StereoSync

REQUEST = 61


@dataclass(frozen=True)
class Sample:
    time_us: int        # the inertial unit's sample time, controller clock
    kind: str           # 'ACCEL' (m/s^2) or 'GYRO' (rad/s, uncalibrated: x y z then the bias it estimates)
    sequence: int       # the sensor's own 8-bit report counter
    status: int         # the sensor's accuracy, 0 to 3
    values: tuple


@dataclass(frozen=True)
class Notice:
    what: str           # 'stream', 'relock', 'camera lost', 'camera back', 'camera failed', 'controller restart'
    detail: object = None


def sample_of(record):
    """The Sample an IMU record carries, or None."""
    if record.kind != 'IMU' or len(record.fields) < 7:
        return None
    try:
        return Sample(int(record.fields[1]), record.fields[0], int(record.fields[2]), int(record.fields[3]),
                      tuple(float(v) for v in record.fields[4:]))
    except ValueError:
        return None


class Rig:
    def __init__(self, feed, period_us=8328, high_us=3200, lock_steps=(4, 10), on_item=None):
        self.feed, self.on_item = feed, on_item
        self._stream = ('stream', REQUEST, period_us, high_us, *lock_steps)
        self.sync = StereoSync()
        self.relocks = 0
        self._streamed = False
        self._restarts_seen = 0
        self._last_sample = {}

    def start(self):
        self.feed.command(*self._stream)

    def stop(self):
        self.feed.command('stop')

    def _ask_again(self):
        self.feed.command('stop')
        self.feed.command(*self._stream)

    def poll(self, timeout=0.002):
        out = []
        for item in self.feed.take(timeout=timeout):
            if self.on_item:
                self.on_item(item)
            out += self._handle(item)
        if self.sync.lock_failed:
            # A frame lost inside the first ones: the lock cannot be unique. Ask for a new stream.
            self.sync.lock_failed = False
            self.relocks += 1
            out.append(Notice('relock'))
            self._ask_again()
        return out

    def _handle(self, item):
        if item[0] == 'frame':
            _, side, _, pts, data = item
            return list(self.sync.frame(side, pts, data))
        if item[0] == 'camera':
            side, what = item[1], item[2]
            if what == 'back':
                # Its clock may have restarted: it alone locks again, on a new stream's anchors.
                self.sync.reset(side)
                self._ask_again()
            return [Notice('camera ' + what, item[1:])]
        if item[0] != 'record':
            return []
        record = item[1]
        if record.kind == 'IMU':
            sample = sample_of(record)
            last = self._last_sample.get(sample.kind) if sample else None
            if sample is None or (last is not None and sample.time_us <= last):
                return []          # never hand a filter a time that does not advance
            self._last_sample[sample.kind] = sample.time_us
            return [sample]
        if record.kind == 'ACK' and record.fields[:2] == (str(REQUEST), '0'):
            restarts = getattr(self.feed, 'stats', {}).get('restarts', 0)
            if not self._streamed or restarts != self._restarts_seen:
                # The first stream, or one on a rebooted controller's new clock: start over.
                self.sync.start()
                self._last_sample.clear()
                notice = Notice('controller restart' if self._streamed else 'stream')
            else:
                self.sync.restream()
                notice = Notice('stream')
            self._streamed, self._restarts_seen = True, restarts
            return [notice]
        if record.kind == 'EDGE' and len(record.fields) >= 3 and record.fields[1] == '1' and record.fields[0] in ('L', 'R'):
            try:
                return list(self.sync.strobe(record.fields[0], int(record.fields[2])))
            except ValueError:
                return []
        return []
