"""The vehicle computer's clock against the controller's, from when the controller's lines arrive.

A line reaches the host some latency after its edge happened on the controller, never
before, so host time minus controller time is the clocks' offset plus a latency that is
at least the link's floor. The lower envelope of that difference, taken per second and
fitted with a line through the seconds around each instant (the two crystals drift, and
a warming one at a changing rate), is the offset plus that floor. Measured on
Kutum, it puts a sensor register read on the controller clock well enough to compare
its frame counter with the strobes exactly (findings.md).
"""
BUCKET_US = 1_000_000
LATE_US = 5_000          # a second's minimum this far above the line was read late: measured spread 0.6 ms
NEAR_US = 10_000_000       # the line is fitted to the minima this close: a warming crystal's rate moves


class ClockMap:
    def __init__(self):
        self._low = {}            # second -> (host - controller, controller) at its minimum

    def add(self, host_us, controller_us):
        bucket = int(controller_us // BUCKET_US)
        d = host_us - controller_us
        if bucket not in self._low or d < self._low[bucket][0]:
            self._low[bucket] = (d, controller_us)

    def _line(self, near=None):
        points = [(c, d) for d, c in self._low.values() if near is None or abs(c - near) <= NEAR_US]
        line = _fit(points)
        for _ in range(3):         # a line left in a buffer and read late is no floor: drop it, fit again
            kept = [(c, d) for c, d in points if d - (line[1] + line[0] * c) <= LATE_US] if line else points
            if len(kept) == len(points) or not kept:
                break
            points, line = kept, _fit(kept)
        return line

    def controller_us(self, host_us):
        """The controller time of a host instant, or None before any line has arrived."""
        line = self._line()
        if line is None:
            return None
        guess = (host_us - line[1]) / (1.0 + line[0])
        slope, offset = self._line(near=guess) or line
        return (host_us - offset) / (1.0 + slope)

    def host_us(self, controller_us):
        line = self._line(near=controller_us) or self._line()
        if line is None:
            return None
        slope, offset = line
        return controller_us * (1.0 + slope) + offset


def _fit(points):
    """Least squares (slope, offset) of host minus controller against controller time."""
    if not points:
        return None
    if len(points) == 1:
        return 0.0, points[0][1]
    n = len(points)
    mc = sum(c for c, _ in points) / n
    md = sum(d for _, d in points) / n
    scc = sum((c - mc) ** 2 for c, _ in points)
    slope = sum((c - mc) * (d - md) for c, d in points) / scc if scc else 0.0
    return slope, md - slope * mc
