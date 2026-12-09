"""Every frame named by its own exposure time on the controller's clock.

Each frame's UVC payload metadata carries the camera's PTS, its own 48 MHz
clock at the exposure. The controller timestamps every exposure's strobe edge
on its clock, the clock the inertial unit is stamped on. One straight line maps
camera time to controller time (the two crystals differ by about 65 ppm), and
with it every frame lands on the strobe of the exposure that made it.

Nothing here guesses. The line is locked only when one alignment of frames to
strobes fits and every other is far off, which the stream's two anchor gaps
guarantee at its start; a periodic stretch with no anchor is refused. After
the lock a frame that lands on no strobe is refused, a lost frame is counted
from the strobes it skipped, and stereo pairs are only frames of one exposure.
Measured on Kutum, 2026-12-09: worst residual 0.5 us at 120 Hz (findings.md).
"""
import bisect
from collections import deque
from dataclasses import dataclass

LOCK_FIT_US = 5.0        # the measured worst residual is 0.5 us
LOCK_MARGIN_US = 1000.0  # the next alignment measured 25 000 us off
PLACE_US = 100.0         # a period is 8 328 us; a frame this far off is not explained
PAIR_US = 50.0           # left and right strobes of one trigger: within 1 us measured
WINDOW = 400             # pairs kept for the running fit
STALE_SKIP = 4           # frames ahead of a stream's first: one stranded by the last stop, measured


def unwrap32(values):
    """A 32-bit counter made continuous."""
    out, offset = [], 0
    for value in values:
        if out and value + offset < out[-1] - 2**31:
            offset += 2**32
        out.append(value + offset)
    return out


def _fit(pairs):
    n = len(pairs)
    mx = sum(x for x, _ in pairs) / n
    my = sum(y for _, y in pairs) / n
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    if sxx == 0:
        return None
    a = sum((x - mx) * (y - my) for x, y in pairs) / sxx
    return a, my - a * mx


def _worst(pairs, line):
    a, b = line
    return max(abs(y - (a * x + b)) for x, y in pairs)


def lock_offset(pts_us, strobe_us):
    """The k for which frame i is strobe i + k, or None unless exactly one k fits."""
    scored = []
    for k in range(len(strobe_us) - len(pts_us) + 1):
        pairs = list(zip(pts_us, strobe_us[k:k + len(pts_us)]))
        line = _fit(pairs)
        if line is not None:
            scored.append((_worst(pairs, line), k))
    scored.sort()
    if not scored or scored[0][0] > LOCK_FIT_US:
        return None
    if len(scored) > 1 and scored[1][0] < LOCK_MARGIN_US:
        return None
    return scored[0][1]


@dataclass(frozen=True)
class Placed:
    strobe: int          # index into the strobe series
    time_us: float       # the strobe's rise on the controller clock
    residual_us: float


class FrameClock:
    """One camera's clock mapped onto the controller's, frame by frame."""

    def __init__(self):
        self.line = None
        self.last = None
        self.lost = 0
        self._pairs = deque(maxlen=WINDOW)

    def lock(self, pts_us, strobe_us) -> bool:
        k = lock_offset(pts_us, strobe_us)
        if k is None:
            return False
        self._pairs.extend(zip(pts_us, strobe_us[k:k + len(pts_us)]))
        self.line = _fit(list(self._pairs))
        self.last = None
        return True

    def lock_skipping(self, pts_us, strobe_us, frames):
        """Lock on `frames` frames, skipping up to STALE_SKIP leading ones; how many, or None.

        A camera stopped mid-stream keeps its last exposure and delivers it
        first when streamed again, so the first frame need not be the first strobe's.
        """
        for skip in range(min(STALE_SKIP, len(pts_us) - frames) + 1):
            if self.lock(pts_us[skip:skip + frames], strobe_us):
                return skip
        return None

    def place(self, pts_us, strobe_us):
        """The strobe this frame came from, or None when no strobe explains it."""
        if self.line is None or not strobe_us:
            return None
        a, b = self.line
        predicted = a * pts_us + b
        k = bisect.bisect_left(strobe_us, predicted)
        k = min((i for i in (k - 1, k) if 0 <= i < len(strobe_us)),
                key=lambda i: abs(strobe_us[i] - predicted))
        residual = strobe_us[k] - predicted
        if abs(residual) > PLACE_US or (self.last is not None and k <= self.last):
            return None
        if self.last is not None:
            self.lost += k - self.last - 1
        self.last = k
        self._pairs.append((pts_us, strobe_us[k]))
        if len(self._pairs) % 50 == 0:
            self.line = _fit(list(self._pairs)) or self.line
        return Placed(k, strobe_us[k], residual)


def pair(left, right):
    """(left, right) for every exposure both cameras placed; anything else unpaired."""
    lefts = sorted((p for p in left if p is not None), key=lambda p: p.time_us)
    rights = sorted((p for p in right if p is not None), key=lambda p: p.time_us)
    out, j = [], 0
    for p in lefts:
        while j < len(rights) and rights[j].time_us < p.time_us - PAIR_US:
            j += 1
        if j < len(rights) and abs(rights[j].time_us - p.time_us) <= PAIR_US:
            out.append((p, rights[j]))
            j += 1
    return out
