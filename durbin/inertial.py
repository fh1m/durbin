"""The inertial stream beside the frames: every sample there, in order, on the controller clock.

An `IMU` record is `<ACCEL|GYRO>,<sample us>,<sensor sequence>,<status>,...`: the sample
time is the BNO08x's own timestamp carried onto the controller clock, the clock the
strobes are on, and the sequence is the sensor's 8-bit report counter, so a skipped
sample shows as a break whether the sensor, the controller or the link lost it.
"""
from dataclasses import dataclass, field


@dataclass
class Channel:
    samples: int = 0
    breaks: int = 0             # samples the sensor's own counter says are missing
    backwards: int = 0          # a sample time before the one before it
    repeated: int = 0           # a sample time equal to the one before it
    worst_back_us: int = 0      # the largest step back, over the whole stream
    steps_back: list = field(default_factory=list)   # (time before, time, sequence) of the first few
    longest_gap_us: int = 0
    first_us: int = None
    last_us: int = None
    _sequence: int = field(default=None, repr=False)

    @property
    def rate_hz(self):
        span = (self.last_us - self.first_us) / 1e6 if self.samples > 1 else 0
        return (self.samples - 1) / span if span else 0.0


class SensorClock:
    """The controller's sample times against the BNO08x's own hardware timestamps (IMURAW).

    The sensor does not sample on a fixed grid (its own clock shows spacings 7.1 to 8.5 ms at a
    7.8 ms rate), so a sample count is no clock to judge timestamps by; its timestamp is.
    """

    def __init__(self):
        self.points, self._base = [], None

    def add(self, controller_us, sensor_us):
        if self._base is None:
            self._base = (sensor_us, controller_us)
        self.points.append((((sensor_us - self._base[0]) % 2**32), controller_us - self._base[1]))

    def longest_gap_us(self):
        """The longest time between two raw reports on the sensor's own clock, or None."""
        if len(self.points) < 2:
            return None
        return max(b[0] - a[0] for a, b in zip(self.points, self.points[1:]))

    def fit(self):
        """(rate, worst residual in us) of controller time against sensor time, or None."""
        n = len(self.points)
        if n < 3:
            return None
        mx = sum(x for x, _ in self.points) / n
        my = sum(y for _, y in self.points) / n
        sxx = sum((x - mx) ** 2 for x, _ in self.points)
        if not sxx:
            return None
        rate = sum((x - mx) * (y - my) for x, y in self.points) / sxx
        return rate, max(abs(y - my - rate * (x - mx)) for x, y in self.points)


class Inertial:
    def __init__(self):
        self.channels, self.clocks = {}, {}

    def record(self, record):
        if record.kind == 'IMURAW' and len(record.fields) >= 4:
            try:
                self.clocks.setdefault(record.fields[1], SensorClock()).add(int(record.fields[2]), int(record.fields[3]))
            except ValueError:
                pass
            return
        if record.kind != 'IMU' or len(record.fields) < 3:
            return
        try:
            name, at, sequence = record.fields[0], int(record.fields[1]), int(record.fields[2])
        except ValueError:
            return
        c = self.channels.setdefault(name, Channel())
        if c._sequence is not None:
            c.breaks += (sequence - c._sequence - 1) % 256
            if at == c.last_us:
                c.repeated += 1
            elif at < c.last_us:
                c.backwards += 1
                c.worst_back_us = max(c.worst_back_us, c.last_us - at)
                if len(c.steps_back) < 5:
                    c.steps_back.append((c.last_us, at, sequence))
            else:
                c.longest_gap_us = max(c.longest_gap_us, at - c.last_us)
        else:
            c.first_us = at
        c._sequence, c.last_us = sequence, at
        c.samples += 1
