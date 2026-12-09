"""Every frame named by its own exposure time, never by its arrival or its count.

Kutum, 2026-12-09: each frame's UVC metadata carries the camera's 48 MHz PTS;
fitted to the controller's strobe edges, frame k was strobe k on both cameras,
worst residual 0.5 us at 120 Hz, and the stream's anchor gaps made the match
unique (the next alignment was 25 ms off).
"""
from durbin.sync import FrameClock, lock_offset, pair, unwrap32

PERIOD = 8328.0
PPM = 65e-6


def strobes(n, start=1_000_000.0, period=PERIOD):
    """Controller-clock strobe rises: the stream's two anchors, then the period."""
    times, t = [], start
    for gap in [33333.0, 36460.0] + [period] * (n - 3):
        times.append(t)
        t += gap
    times.append(t)
    return times


def pts_of(strobe_times, offset=-5_000_000.0):
    """The camera's PTS (us) for each exposure: its own clock, 65 ppm away."""
    return [(s + offset) / (1 + PPM) for s in strobe_times]


def test_the_anchors_lock_the_first_frame_to_its_strobe():
    s = strobes(300)
    assert lock_offset(pts_of(s[:200]), s) == 0
    assert lock_offset(pts_of(s[1:200]), s) == 1      # the second anchor gap is enough
    assert lock_offset(pts_of(s[5:200]), s) is None   # past both anchors: periodic, refused


def test_a_periodic_stream_with_no_anchor_is_refused_not_guessed():
    s = strobes(300)[10:]
    assert lock_offset(pts_of(s[:200]), s) is None


def test_every_frame_lands_on_its_strobe_to_a_microsecond():
    s = strobes(400)
    clock = FrameClock()
    assert clock.lock(pts_of(s[:60]), s)
    placed = [clock.place(p, s) for p in pts_of(s)]
    assert [m.strobe for m in placed] == list(range(len(s)))
    assert max(abs(m.residual_us) for m in placed) < 1.0
    assert clock.lost == 0


def test_a_lost_frame_is_counted_and_never_shifts_the_ones_after_it():
    s = strobes(200)
    clock = FrameClock()
    clock.lock(pts_of(s[:60]), s)
    frames = pts_of(s)
    del frames[120]
    placed = [clock.place(p, s) for p in frames]
    assert [m.strobe for m in placed][119:122] == [119, 121, 122]
    assert clock.lost == 1


def test_a_frame_no_strobe_explains_is_refused():
    s = strobes(200)
    clock = FrameClock()
    clock.lock(pts_of(s[:60]), s)
    stray = pts_of([s[100] + PERIOD / 2])[0]
    assert clock.place(stray, s) is None


def test_before_a_lock_nothing_is_placed():
    s = strobes(100)
    assert FrameClock().place(pts_of(s)[0], s) is None


def test_stereo_pairs_only_frames_of_the_same_exposure():
    left, right = strobes(50), [t + 0.8 for t in strobes(50)]
    lc, rc = FrameClock(), FrameClock()
    lc.lock(pts_of(left[:40]), left)
    rc.lock(pts_of(right[:40], offset=-9_000_000.0), right)
    lf = [lc.place(p, left) for p in pts_of(left)]
    rp = pts_of(right, offset=-9_000_000.0)
    del rp[30]                                  # the right camera lost one frame
    rf = [rc.place(p, right) for p in rp]
    pairs = pair(lf, rf)
    assert len(pairs) == 49
    assert all(abs(a.time_us - b.time_us) < 2 for a, b in pairs)
    assert 30 not in [a.strobe for a, _ in pairs]


def test_the_camera_clock_wraps_at_32_bits():
    assert unwrap32([2**32 - 10, 5, 20]) == [2**32 - 10, 2**32 + 5, 2**32 + 20]


def test_a_frame_stranded_by_the_last_stop_is_skipped_before_the_lock():
    s = strobes(300)
    stale = [pts_of(s[:1])[0] - 2_000_000.0]
    clock = FrameClock()
    assert clock.lock_skipping(stale + pts_of(s[:200]), s, 60) == 1
    assert FrameClock().lock_skipping(pts_of(s[:200]), s, 60) == 0
