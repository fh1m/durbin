"""Which picture came from which exposure, read from the pictures themselves.

The exposure time is stepped between two values while the trigger runs. The
strobe pin gives the width of every exposure; the mean brightness of every
picture follows the exposure that made it. A step is seen once in each series,
and the difference of the two positions is the offset between picture number
and exposure number.
"""


def _middle(values):
    """Halfway between the two levels, taken from the tenth and ninetieth
    percentiles so a few stray values at either end do not move it."""
    ordered = sorted(values)
    edge = len(ordered) // 10
    return (ordered[edge] + ordered[-1 - edge]) / 2


def steps(values):
    """Indices where the series crosses from one of its two levels to the other."""
    if len(values) < 2:
        return []
    middle = _middle(values)
    high = [v > middle for v in values]
    return [i for i in range(1, len(high)) if high[i] != high[i - 1]]


def two_levels(values, least_ratio=1.5):
    """True when the series really has two levels, so that a step means something."""
    if not values:
        return False
    middle = _middle(values)
    low = [v for v in values if v <= middle]
    top = [v for v in values if v > middle]
    if not low or not top:
        return False
    return (sum(top) / len(top)) >= least_ratio * max(sum(low) / len(low), 1e-9)


def offsets(exposure_widths, picture_brightness):
    """Picture index minus exposure index at every step, or None when the steps do not pair up.

    0 everywhere means picture i shows exposure i. A steady 1 means every
    picture shows the exposure before the one with its number.
    """
    a, b = steps(exposure_widths), steps(picture_brightness)
    if not a or len(a) != len(b):
        return None
    return [j - i for i, j in zip(a, b)]


def latest_before(starts, arrivals):
    """For each arrival, the index of the latest start at or before it (-1 when none)."""
    out, i = [], -1
    for arrival in arrivals:
        while i + 1 < len(starts) and starts[i + 1] <= arrival:
            i += 1
        out.append(i)
    return out


def disagreements(exposure_widths, picture_brightness, matched, back=0):
    """Pictures whose brightness level is not the level of the exposure `back` before their match."""
    middle_w = (min(exposure_widths) + max(exposure_widths)) / 2
    middle_b = (min(picture_brightness) + max(picture_brightness)) / 2
    return sum((exposure_widths[m - back] > middle_w) != (b > middle_b)
               for m, b in zip(matched, picture_brightness) if m - back >= 0)


def phase(starts, arrivals, period):
    """The typical arrival time relative to the nearest start, in (-period/2, period/2].

    Arrivals a little after a start and arrivals a little before one are the
    same cluster; a plain median would split it.
    """
    import math
    matched = latest_before(starts, arrivals)
    angles = [2 * math.pi * ((a - starts[m]) % period) / period for a, m in zip(arrivals, matched) if m >= 0]
    if not angles:
        return 0.0
    mean = math.atan2(sum(map(math.sin, angles)), sum(map(math.cos, angles)))
    return mean * period / (2 * math.pi)


def nearest_in_time(starts, arrivals, period):
    """Match each arrival to the start nearest its cluster, tolerant of jitter around a start."""
    shift = period / 2 - phase(starts, arrivals, period)
    return latest_before(starts, [a + shift for a in arrivals])


def by_count(exposure_widths, picture_brightness, least_steps=3):
    """Exposure index minus picture index, the same for every picture, or None.

    Host arrival times cannot name a picture at 120 Hz: USB delivers frames with
    jitter of half a period. Counting can. The offset is read at every step of
    the exposure and must be the same at all of them, and with it every
    picture must show its exposure's level; a lost or extra picture between two
    steps changes the offset and is refused, never guessed across.
    """
    found = offsets(exposure_widths, picture_brightness)
    if found is None or len(found) < least_steps or len(set(found)) != 1:
        return None
    shift = -found[0]
    pairs = [(k, k + shift) for k in range(len(picture_brightness)) if 0 <= k + shift < len(exposure_widths)]
    if len(pairs) < len(picture_brightness) - abs(shift):
        return None
    wide, bright = _middle(exposure_widths), _middle(picture_brightness)
    if any((picture_brightness[k] > bright) != (exposure_widths[e] > wide) for k, e in pairs):
        return None
    return shift
