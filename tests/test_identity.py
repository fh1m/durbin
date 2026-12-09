from durbin.identity import by_count, offsets, steps, two_levels


def series(blocks, low, high, length=20):
    out = []
    for n in range(blocks):
        out += [high if n % 2 else low] * length
    return out


def test_steps_are_found_where_the_level_changes():
    assert steps(series(3, 300, 1500)) == [20, 40]


def test_a_picture_that_shows_its_own_exposure_has_offset_zero():
    widths = series(4, 300, 1500)
    assert offsets(widths, [w / 10 for w in widths]) == [0, 0, 0]


def test_pictures_one_late_are_seen_as_one_late():
    widths = series(4, 300, 1500)
    brightness = [30.0] + [w / 10 for w in widths[:-1]]
    assert offsets(widths, brightness) == [1, 1, 1]


def test_a_missing_step_is_refused_rather_than_paired_with_a_neighbour():
    widths = series(4, 300, 1500)
    assert offsets(widths, [w / 10 for w in widths[:50]]) is None


def test_a_flat_series_is_not_two_levels():
    assert not two_levels([100, 101, 99, 100])
    assert two_levels(series(2, 30, 150))


def test_each_arrival_is_matched_to_the_latest_start_before_it():
    from durbin.identity import latest_before
    assert latest_before([0, 33, 66, 100], [5, 40, 41, 104, 200]) == [0, 1, 1, 3, 3]
    assert latest_before([10, 20], [5]) == [-1]


def test_brightness_names_the_exposure_that_made_the_picture():
    from durbin.identity import disagreements, latest_before
    widths = series(4, 300, 1500)
    starts = [33 * i for i in range(len(widths))]
    own = [w / 10 for w in widths]                       # each picture shows its own exposure
    matched = latest_before(starts, [s + 4 for s in starts])
    assert disagreements(widths, own, matched) == 0
    assert disagreements(widths, own, matched, back=1) == 3
    held = [30.0] + own[:-1]                             # each picture shows the exposure before
    assert disagreements(widths, held, matched) == 3
    assert disagreements(widths, held, matched, back=1) == 0


def test_arrivals_that_jitter_around_a_start_keep_one_exposure_each():
    from durbin.identity import latest_before, nearest_in_time
    starts = [33 * i for i in range(10)]
    arrivals = [s + d for s, d in zip(starts, [2, -1, 3, 0, -2, 1, 4, -1, 2, 0])]
    assert nearest_in_time(starts, arrivals, 33) == list(range(10))
    assert latest_before(starts, arrivals) != list(range(10))   # the plain match is what breaks


def test_a_few_stray_values_do_not_move_the_levels():
    """Kutum, 120 Hz: a handful of 800 us exposures at the start, then 3 000
    and 5 000 us alternating. The stray ones dragged the middle below 3 000
    and the series read as one level."""
    from durbin.identity import steps, two_levels
    series = [800] * 4 + ([2900] * 120 + [4900] * 120) * 3
    assert two_levels(series)
    assert steps(series) == [124 + 120 * k for k in range(5)]


# Kutum, 2026-12-09, 120 Hz with the lock: host arrival times jitter by half a
# period (USB delivery), so nearest-in-time put a fifth of the pictures on the
# wrong exposure; by count, one shift of 2 explained all 954 pictures on both cameras.

def test_by_count_a_steady_shift_names_every_picture():
    widths = series(6, 600, 1500)
    brightness = [w / 30 for w in widths[2:]]          # picture k is exposure k + 2
    assert by_count(widths, brightness) == 2


def test_by_count_refuses_a_run_with_a_lost_picture():
    widths = series(6, 600, 1500)
    pictures = widths[2:]
    del pictures[50]                                    # one picture never arrived
    assert by_count(widths, [w / 30 for w in pictures]) is None


def test_by_count_refuses_too_few_steps_to_be_sure():
    widths = series(2, 600, 1500)
    assert by_count(widths, [w / 30 for w in widths]) is None
