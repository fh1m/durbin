import random

from durbin.clock import ClockMap


def test_the_lower_envelope_finds_the_offset_and_drift_whatever_the_latency():
    rng = random.Random(4)
    clock, offset, drift = ClockMap(), 7_300_000.0, 40e-6       # 40 ppm apart
    for k in range(20_000):                                       # 20 s of lines every millisecond
        c = 1_000_000 + 1000.0 * k
        latency = 150 + rng.expovariate(1 / 900.0)               # a floor, then a long tail
        if k % 997 == 0:
            latency += 400_000                                    # a stalled host now and then
        clock.add(c * (1 + drift) + offset + latency, c)
    for c in (2_000_000.0, 11_000_000.0, 20_000_000.0):
        host = c * (1 + drift) + offset
        assert abs(clock.controller_us(host + 150) - c) < 60      # within the floor's own spread
        assert abs(clock.host_us(c) - host - 150) < 60


def test_nothing_is_known_before_a_line_arrives():
    assert ClockMap().controller_us(5.0) is None


def test_a_drift_that_changes_over_the_run_is_followed_locally():
    # A busy Pi warms, and its crystal's rate moves with it: one line over minutes was
    # measured to misplace reads by enough to fail a run whose exposures were all exact.
    rng = random.Random(9)
    clock, offset = ClockMap(), 3_000_000.0

    def host_of(c):                       # rate error ramps from 0 to 60 ppm over 180 s
        s = (c - 1_000_000) / 1e6
        return c + offset + 60e-6 * s * s / 360 * 1e6 * 2

    for k in range(180_000):
        c = 1_000_000 + 1000.0 * k
        clock.add(host_of(c) + 150 + rng.expovariate(1 / 900.0), c)
    for c in (5e6, 60e6, 120e6, 178e6):
        assert abs(clock.controller_us(host_of(c) + 150) - c) < 100


def test_a_stale_line_read_seconds_late_does_not_bend_the_line():
    # Measured on Kutum: a line left from the previous run, read 6.7 s after its edge, moved
    # the first reads of the next run by more than a second.
    rng = random.Random(2)
    clock, offset = ClockMap(), 5_000_000.0
    clock.add(1_000_000 + offset + 6_700_000, 1_000_000)
    for k in range(30_000):
        c = 8_000_000 + 1000.0 * k
        clock.add(c + offset + 150 + rng.expovariate(1 / 900.0), c)
    for c in (8_500_000.0, 20_000_000.0):
        assert abs(clock.controller_us(c + offset + 150) - c) < 100
