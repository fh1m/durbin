"""Stereo pairs, live: each frame of both cameras on its own exposure, or nothing.

Feed it the controller's strobe rises and each camera's frames as they come;
it gives back pairs of frames from one exposure, each stamped with that
exposure's strobe time on the controller clock, the clock the inertial unit is
stamped on. It never pairs by arrival or by count.

A stream is locked from its start, where the two anchor gaps make the match of
frames to strobes unique (`durbin.sync`). The first stream, or one after the
controller rebooted, is announced with `start()`; a later stream on the same
controller clock with `restream()`, which keeps a lock. Until both cameras lock, nothing comes out, and a lock that cannot
be made (a frame lost inside the first ones) is reported by `lock_failed`, for
the caller to ask the stream again. A frame is placed only once strobes after
it have arrived, because the controller's edges and the camera's frames come
over different USB links with different delays.
"""
from collections import deque
from dataclasses import dataclass

from durbin.sync import PAIR_US, PLACE_US, FrameClock

PTS_TICKS_PER_US = 48.0
LOCK_FRAMES = 60
LOCK_GIVE_UP = 3 * LOCK_FRAMES   # frames per camera after which a lock is called failed
HOLD = 240                       # frames held per camera waiting for their strobes (2 s at 120 Hz)
STROBES_KEPT = 4096


@dataclass(frozen=True)
class Pair:
    time_us: float      # the left strobe's rise, controller clock
    apart_us: float     # right strobe minus left strobe
    left: object
    right: object


class _Side:
    def __init__(self):
        self.clock = FrameClock()
        self.strobes = []          # controller time of each strobe rise since start()
        self.base = 0              # strobe index of strobes[0]
        self.waiting = deque()     # (pts in us, payload) not yet placed
        self.placed = deque()      # (strobe time, payload)
        self.frames = 0
        self.refused = 0
        self.tried = 0             # frames seen at the last lock attempt
        self._last_ticks = None
        self._wraps = 0

    def pts_us(self, ticks):
        if self._last_ticks is not None and ticks < self._last_ticks - 2**31:
            self._wraps += 1
        self._last_ticks = ticks
        return (ticks + self._wraps * 2**32) / PTS_TICKS_PER_US


class StereoSync:
    def __init__(self):
        self.sides = {'L': _Side(), 'R': _Side()}
        self.unpaired = 0
        self.lock_failed = False

    def start(self):
        """A new stream: everything before it is forgotten."""
        self.sides = {'L': _Side(), 'R': _Side()}
        self.lock_failed = False

    def restream(self):
        """The controller streams again on the same clock: a lock holds, an unlocked side starts over.

        A lock is the line from a camera's clock to the controller's, and both clocks run on
        through a new stream, a lost frame or a bridge that restarts its sensor. Only a
        controller that rebooted (its clock restarted) needs start().
        """
        for name, s in self.sides.items():
            if s.clock.line is None:
                self.sides[name] = _Side()
        self.lock_failed = False

    def reset(self, side):
        """This camera's clock may have restarted (it left the bus and came back): start it over.

        It locks again on the next stream's anchors; the other camera keeps its lock.
        """
        self.sides[side] = _Side()

    @property
    def locked(self):
        return all(s.clock.line is not None for s in self.sides.values())

    @property
    def lost(self):
        return {name: s.clock.lost for name, s in self.sides.items()}

    def strobe(self, side, time_us):
        s = self.sides[side]
        s.strobes.append(float(time_us))
        if len(s.strobes) > 2 * STROBES_KEPT and s.clock.line is not None:
            cut = len(s.strobes) - STROBES_KEPT
            del s.strobes[:cut]
            s.base += cut
            if s.clock.last is not None:
                s.clock.last -= cut
        return self._advance()

    def frame(self, side, pts_ticks, payload=None):
        s = self.sides[side]
        s.frames += 1
        s.waiting.append((s.pts_us(pts_ticks), payload))
        if len(s.waiting) > HOLD:
            s.waiting.popleft()
            s.refused += 1
        return self._advance()

    def _advance(self):
        for s in self.sides.values():
            if s.clock.line is None:
                self._try_lock(s)
            else:
                self._place(s)
        return self._pairs()

    def _try_lock(self, s):
        if len(s.waiting) < LOCK_FRAMES or len(s.strobes) < LOCK_FRAMES + 2:
            return
        if s.tried and s.frames - s.tried < 10:
            return              # a fit of every alignment is costly on the Pi; try every 10 frames
        s.tried = s.frames
        held = [p for p, _ in s.waiting]
        skip = s.clock.lock_skipping(held, s.strobes[:LOCK_GIVE_UP], LOCK_FRAMES)
        if skip is not None:
            for _ in range(skip):
                s.waiting.popleft()
                s.refused += 1
            self._place(s)
            return
        if s.frames >= LOCK_GIVE_UP:
            self.lock_failed = True

    def _place(self, s):
        a, b = s.clock.line
        while s.waiting:
            pts, payload = s.waiting[0]
            if not s.strobes or s.strobes[-1] < a * pts + b + PLACE_US:
                return          # its strobe may still be on its way
            s.waiting.popleft()
            placed = s.clock.place(pts, s.strobes)
            if placed is None:
                s.refused += 1
            else:
                s.placed.append((placed.time_us, payload))

    def _pairs(self):
        left, right = self.sides['L'].placed, self.sides['R'].placed
        out = []
        while left and right:
            tl, tr = left[0][0], right[0][0]
            if abs(tr - tl) <= PAIR_US:
                out.append(Pair(tl, tr - tl, left.popleft()[1], right.popleft()[1]))
            elif tl < tr:
                left.popleft()
                self.unpaired += 1
            else:
                right.popleft()
                self.unpaired += 1
        return out
