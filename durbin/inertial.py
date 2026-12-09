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
    backwards: int = 0          # a sample time not after the one before it
    longest_gap_us: int = 0
    first_us: int = None
    last_us: int = None
    _sequence: int = field(default=None, repr=False)

    @property
    def rate_hz(self):
        span = (self.last_us - self.first_us) / 1e6 if self.samples > 1 else 0
        return (self.samples - 1) / span if span else 0.0


class Inertial:
    def __init__(self):
        self.channels = {}

    def record(self, record):
        if record.kind != 'IMU' or len(record.fields) < 3:
            return
        try:
            name, at, sequence = record.fields[0], int(record.fields[1]), int(record.fields[2])
        except ValueError:
            return
        c = self.channels.setdefault(name, Channel())
        if c._sequence is not None:
            c.breaks += (sequence - c._sequence - 1) % 256
            if at <= c.last_us:
                c.backwards += 1
            else:
                c.longest_gap_us = max(c.longest_gap_us, at - c.last_us)
        else:
            c.first_us = at
        c._sequence, c.last_us = sequence, at
        c.samples += 1
