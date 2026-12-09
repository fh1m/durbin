"""Edges to exposures.

The strobe receivers invert: the camera's strobe going high (exposure start)
is a falling edge at the controller, and exposure end is the rising edge.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Exposure:
    start_us: int
    width_us: int


def trigger_rises(edges):
    return [e.time_us for e in edges if e.channel == 'T' and e.high]


def exposures(edges, channel, max_width_us=50_000):
    """Each complete exposure on one strobe input, in order.

    A start with no end inside max_width_us is dropped, never guessed.
    """
    found, start = [], None
    for edge in edges:
        if edge.channel != channel:
            continue
        if not edge.high:
            start = edge.time_us
        elif start is not None:
            if 0 < edge.time_us - start <= max_width_us:
                found.append(Exposure(start, edge.time_us - start))
            start = None
    return found


def trigger_to_exposure(triggers, shots, window_us=8_000):
    """Delay from each trigger to the exposure it caused; None where none followed."""
    delays, index = [], 0
    for trigger in triggers:
        while index < len(shots) and shots[index].start_us < trigger:
            index += 1
        hit = index < len(shots) and shots[index].start_us - trigger <= window_us
        delays.append(shots[index].start_us - trigger if hit else None)
    return delays


def stereo_skew(left, right, window_us=4_000):
    """Right minus left exposure start, for each left exposure with a right partner."""
    skews, index = [], 0
    for shot in left:
        while index < len(right) - 1 and abs(right[index + 1].start_us - shot.start_us) < abs(
                right[index].start_us - shot.start_us):
            index += 1
        if right and abs(right[index].start_us - shot.start_us) <= window_us:
            skews.append(right[index].start_us - shot.start_us)
    return skews


def suspect_pairs(left, right, max_skew_us=5, max_width_change_us=20):
    """Indices of stereo pairs that should not be used as one instant.

    A pair is suspect when the two exposures did not start together, when
    their widths differ, or when the width is not the typical one: at 120 Hz
    the cameras re-time themselves about every 110 s and cut one exposure
    short as they do (findings.md, Trigger regimes).
    """
    if not left or len(left) != len(right):
        return None
    typical = sorted(shot.width_us for shot in left)[len(left) // 2]
    return [i for i, (a, b) in enumerate(zip(left, right))
            if abs(b.start_us - a.start_us) > max_skew_us
            or abs(a.width_us - b.width_us) > max_width_change_us
            or abs(a.width_us - typical) > max_width_change_us
            or abs(b.width_us - typical) > max_width_change_us]


# After an exposure ends the cameras take a trigger again only about 8 164 us
# later (docs/findings.md, Trigger regimes): measured from pulse to pulse, the
# exposure plus 9 440 us.
SLAVED_GAP_US = 9440


def min_slaved_period_us(exposure_us: int) -> int:
    """The shortest trigger period at which every pulse starts its own exposure."""
    return exposure_us + SLAVED_GAP_US
