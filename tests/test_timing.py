from durbin.protocol import Edge
from durbin.timing import Exposure, exposures, stereo_skew, trigger_rises, trigger_to_exposure


def train(period, count, delay, width, skew=0, drop_right=()):
    edges = []
    for n in range(count):
        t = 1_000_000 + n * period
        edges += [Edge('T', True, t), Edge('T', False, t + 3200),
                  Edge('L', False, t + delay), Edge('L', True, t + delay + width)]
        if n not in drop_right:
            edges += [Edge('R', False, t + delay + skew), Edge('R', True, t + delay + skew + width)]
    return sorted(edges, key=lambda e: e.time_us)


def test_a_clean_train_gives_one_exposure_per_trigger():
    edges = train(8328, 100, 1276, 600)
    left = exposures(edges, 'L')
    assert len(trigger_rises(edges)) == len(left) == 100
    assert {shot.width_us for shot in left} == {600}
    assert set(trigger_to_exposure(trigger_rises(edges), left)) == {1276}


def test_skew_has_the_sign_of_right_minus_left():
    edges = train(33333, 20, 1276, 800, skew=37)
    assert set(stereo_skew(exposures(edges, 'L'), exposures(edges, 'R'))) == {37}


def test_a_missing_right_exposure_is_not_paired_with_a_neighbour():
    edges = train(8328, 10, 1276, 600, drop_right={4})
    left, right = exposures(edges, 'L'), exposures(edges, 'R')
    assert len(right) == 9 and len(stereo_skew(left, right)) == 9
    assert trigger_to_exposure(trigger_rises(edges), right)[4] is None


def test_an_unfinished_exposure_is_dropped():
    edges = [Edge('L', False, 10), Edge('L', False, 500), Edge('L', True, 1100)]
    assert exposures(edges, 'L') == [Exposure(500, 600)]
    assert exposures([Edge('L', False, 0), Edge('L', True, 90_000)], 'L') == []


def test_a_cut_short_exposure_and_a_skewed_pair_are_flagged():
    from durbin.timing import Exposure, suspect_pairs
    left = [Exposure(8328 * i, 604) for i in range(10)]
    right = [Exposure(8328 * i, 604) for i in range(10)]
    assert suspect_pairs(left, right) == []
    left[4] = right[4] = Exposure(8328 * 4, 427)          # both cut short together
    right[7] = Exposure(8328 * 7 + 1499, 604)             # one camera a frame late
    assert suspect_pairs(left, right) == [4, 7]
    assert suspect_pairs(left, right[:-1]) is None        # unequal counts are not paired at all


def test_the_shortest_slaved_period_matches_the_measured_edges():
    """Kutum, 2026-12-09, gap sweeps in 20 us steps (100 us at 8 000): for each
    exposure, the longest gap that was not slaved and the shortest that was."""
    from durbin.timing import min_slaved_period_us
    measured = {600: (10020, 10040), 2000: (11400, 11420), 4000: (13400, 13420),
                5900: (15280, 15300), 8000: (17300, 17400)}
    for exposure, (refused, slaved) in measured.items():
        rule = min_slaved_period_us(exposure)
        assert rule > refused, (exposure, rule)
        assert rule - slaved <= 60, (exposure, rule)
