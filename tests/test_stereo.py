"""Live stereo pairs: frames of one exposure, stamped on the controller clock, or nothing.

The two USB links deliver strobe edges and frames with different delays, so
the order of arrival is shuffled here on purpose; a frame or an edge lost
anywhere must cost that exposure only, never pair two exposures.
"""
import random

from durbin.stereo import PTS_TICKS_PER_US, StereoSync

from test_sync import pts_of, strobes


def feed(sync, events):
    out = []
    for kind, side, value in events:
        out += sync.strobe(side, value) if kind == 'strobe' else sync.frame(side, value, payload=(side, value))
    return out


def stream(n, drop=(), late_us=3000.0, seed=1):
    """Strobe and frame events in arrival order: frames arrive late_us after their strobe, jittered."""
    rng = random.Random(seed)
    s = strobes(n)
    events = []
    for side, offset in (('L', -5_000_000.0), ('R', -7_000_000.0)):
        for i, (t, p) in enumerate(zip(s, pts_of(s, offset))):
            events.append((t + rng.uniform(0, 4000), 'strobe', side, t + (0.4 if side == 'R' else 0.0)))
            if (side, i) not in drop:
                ticks = int(round(p * PTS_TICKS_PER_US)) % 2**32
                events.append((t + late_us + rng.uniform(0, 4000), 'frame', side, ticks))
    events.sort()
    return s, [e[1:] for e in events]


def test_every_exposure_comes_out_once_paired_and_stamped_with_its_strobe():
    s, events = stream(600)
    sync = StereoSync()
    pairs = feed(sync, events)
    assert sync.locked and not sync.lock_failed
    assert len(pairs) >= 590
    times = [p.time_us for p in pairs]
    assert times == sorted(set(times)) and set(times) <= set(s)
    assert all(abs(p.apart_us - 0.4) < 1e-6 for p in pairs)


def test_a_lost_frame_after_the_lock_costs_that_exposure_only():
    s, events = stream(600, drop={('L', 300)})
    sync = StereoSync()
    pairs = feed(sync, events)
    times = {p.time_us for p in pairs}
    assert s[300] not in times and s[299] in times and s[301] in times
    assert sync.lost == {'L': 1, 'R': 0} and sync.unpaired == 1


def test_a_frame_lost_inside_the_lock_window_is_reported_never_guessed():
    _, events = stream(400, drop={('R', 20)})
    sync = StereoSync()
    pairs = feed(sync, events)
    assert pairs == [] and sync.lock_failed


def test_a_new_stream_forgets_the_old_one_and_locks_again():
    sync = StereoSync()
    _, first = stream(300)
    assert feed(sync, first)
    sync.start()
    s, second = stream(300, seed=2)
    s2 = [t + 50_000_000.0 for t in s]
    shifted = [(k, side, v + 50_000_000.0 if k == 'strobe' else v) for k, side, v in second]
    pairs = feed(sync, shifted)
    assert len(pairs) >= 290 and {p.time_us for p in pairs} <= set(s2)


def test_the_camera_clock_wrapping_its_32_bits_breaks_nothing():
    _, events = stream(600)
    near_wrap = int(2**32 - 300 * 8328 * PTS_TICKS_PER_US)   # wraps mid-stream
    first = next(v for k, side, v in events if k == 'frame' and side == 'L')
    events = [(k, side, (v - first + near_wrap) % 2**32 if k == 'frame' and side == 'L' else v)
              for k, side, v in events]
    sync = StereoSync()
    pairs = feed(sync, events)
    assert len(pairs) >= 590 and sync.lost == {'L': 0, 'R': 0}


def test_frames_of_the_old_stream_arriving_after_the_new_one_was_announced_are_skipped():
    s, events = stream(300)
    sync = StereoSync()
    sync.start()
    stale = [('frame', side, 123_456 + 400_000 * i) for i in range(3) for side in ('L', 'R')]
    pairs = feed(sync, stale + events)
    assert sync.locked and not sync.lock_failed and sync.sides["L"].refused == 3
    assert len(pairs) >= 295 and {p.time_us for p in pairs} <= set(s)


def two_streams(lost_right=range(380, 410), untriggered_at=450, seed=2):
    """Two streams 0.5 s apart on one controller clock; the right camera loses frames across the gap
    and makes one exposure no strobe asked for (a bridge restarting its sensor, measured)."""
    from test_sync import PERIOD
    rng = random.Random(seed)
    first = strobes(400)
    second = strobes(400, start=first[-1] + 500_000.0)
    s = first + second
    events, restream_at = [], first[-1] + 250_000.0
    for side, offset in (('L', -5_000_000.0), ('R', -7_000_000.0)):
        pts = pts_of(s, offset)
        for i, (t, p) in enumerate(zip(s, pts)):
            events.append((t + rng.uniform(0, 4000), 'strobe', side, t + (0.4 if side == 'R' else 0.0)))
            if not (side == 'R' and i in lost_right):
                events.append((t + 3000 + rng.uniform(0, 4000), 'frame', side, int(round(p * PTS_TICKS_PER_US)) % 2**32))
            if side == 'R' and i == untriggered_at:
                odd = pts_of([t + PERIOD / 2], offset)[0]
                events.append((t + PERIOD / 2 + 3000, 'frame', side, int(round(odd * PTS_TICKS_PER_US)) % 2**32))
    events.append((restream_at, 'restream', None, None))
    events.sort(key=lambda e: e[0])
    return first, second, [e[1:] for e in events]


def test_a_new_stream_on_the_same_clock_keeps_the_lock_and_never_pairs_an_untriggered_frame():
    first, second, events = two_streams()
    sync, pairs = StereoSync(), []
    for kind, side, value in events:
        if kind == 'restream':
            sync.restream()
        else:
            pairs += feed(sync, [(kind, side, value)])
    times = [p.time_us for p in pairs]
    assert times == sorted(set(times)) and set(times) <= set(first + second)
    assert all(abs(p.apart_us - 0.4) < 1e-6 for p in pairs)
    missing = [i for i, t in enumerate(second) if t not in set(times)]
    # Only what the right camera lost (the second stream's first 10) and the last exposure,
    # whose frame waits for a strobe after it; a relock would cost the first 60 or more.
    assert missing == list(range(10)) + [399], f'unpaired after the restream: {missing[:20]}'
    assert sync.sides['R'].refused >= 1


def test_a_restream_before_any_lock_starts_that_side_over():
    _, events = stream(30)
    sync = StereoSync()
    feed(sync, events)
    assert not sync.locked
    sync.restream()
    assert all(s.frames == 0 and not s.strobes for s in sync.sides.values())


def test_a_camera_that_returns_with_a_new_clock_relocks_alone():
    """Left leaves the bus for 50 exposures and comes back with its clock restarted; at the
    next stream only the left side starts over, and the right's lock is never touched."""
    rng = random.Random(3)
    first = strobes(400)
    second = strobes(400, start=first[-1] + 500_000.0)
    events = []
    for side, offsets in (('L', (-5_000_000.0, +9_000_000.0)), ('R', (-7_000_000.0, -7_000_000.0))):
        for stream_strobes, offset, base in ((first, offsets[0], 0), (second, offsets[1], 400)):
            for i, (t, p) in enumerate(zip(stream_strobes, pts_of(stream_strobes, offset))):
                events.append((t + rng.uniform(0, 4000), 'strobe', side, t + (0.4 if side == 'R' else 0.0)))
                if not (side == 'L' and 350 <= base + i < 400):
                    events.append((t + 3000 + rng.uniform(0, 4000), 'frame', side,
                                   int(round(p * PTS_TICKS_PER_US)) % 2**32))
    events.append((first[-1] + 250_000.0, 'back', 'L', None))
    events.sort(key=lambda e: e[0])
    sync, pairs = StereoSync(), []
    right_side = None
    for _, kind, side, value in events:
        if kind == 'back':
            right_side = sync.sides['R']
            sync.reset('L')
            sync.restream()
        else:
            pairs += feed(sync, [(kind, side, value)])
    times = {p.time_us for p in pairs}
    assert all(abs(p.apart_us - 0.4) < 1e-6 for p in pairs) and times <= set(first + second)
    assert [i for i, t in enumerate(first) if t not in times] == list(range(350, 400))
    assert [i for i, t in enumerate(second) if t not in times] == [399]
    assert sync.sides['R'] is right_side and sync.sides['R'].refused == 0
