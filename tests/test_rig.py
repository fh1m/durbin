"""Durbin as one device: what a consumer gets, from scripted records and frames."""
from durbin.protocol import Record
from durbin.rig import REQUEST, Notice, Rig, Sample
from durbin.stereo import Pair
from test_stereo import stream


class FakeFeed:
    def __init__(self, items=()):
        self.items, self.commands, self.stats = list(items), [], {'restarts': 0}

    def take(self, timeout=0.01):
        out, self.items = self.items, []
        return out

    def command(self, *call):
        self.commands.append(call)


def ack(n=0):
    return ('record', Record(1, n, 'ACK', (str(REQUEST), '0', '8328', '3200')))


def as_items(events):
    out = []
    for n, (kind, side, value) in enumerate(events):
        if kind == 'strobe':
            out.append(('record', Record(1, n, 'EDGE', (side, '1', str(int(value))))))
        else:
            out.append(('frame', side, n, value, b'jpeg-' + side.encode()))
    return out


def imu(kind, at, seq):
    return ('record', Record(1, 0, 'IMU', (kind, str(at), str(seq), '3', '0.1', '0.2', '9.8')))


def test_pairs_come_out_with_both_pictures_and_their_exposure_time():
    s, events = stream(300)
    feed = FakeFeed([ack()] + as_items(events))
    rig = Rig(feed)
    got = rig.poll()
    pairs = [g for g in got if isinstance(g, Pair)]
    assert got[0] == Notice('stream')
    assert len(pairs) >= 290 and all(p.left == b'jpeg-L' and p.right == b'jpeg-R' for p in pairs)
    assert [p.time_us for p in pairs] == [int(t) for t in s[:len(pairs)]]


def test_inertial_samples_are_handed_over_in_order_and_never_a_time_that_does_not_advance():
    feed = FakeFeed([ack(), imu('GYRO', 1000, 1), imu('ACCEL', 1100, 1), imu('GYRO', 6000, 2),
                     imu('GYRO', 6000, 3), imu('GYRO', 5886, 4), imu('GYRO', 11000, 5)])
    got = [g for g in Rig(feed).poll() if isinstance(g, Sample)]
    assert [(g.kind, g.time_us) for g in got] == [('GYRO', 1000), ('ACCEL', 1100), ('GYRO', 6000), ('GYRO', 11000)]
    assert got[0].values == (0.1, 0.2, 9.8) and got[0].status == 3


def test_a_lock_that_cannot_be_made_asks_for_a_new_stream():
    _, events = stream(300, drop={('L', 5)})
    feed = FakeFeed([ack()] + as_items(events))
    rig = Rig(feed)
    got = rig.poll()
    assert Notice('relock') in got and rig.relocks == 1
    assert feed.commands == [('stop',), ('stream', REQUEST, 8328, 3200, 4, 10)]


def test_a_camera_back_on_the_bus_starts_over_alone():
    s, events = stream(200)
    feed = FakeFeed([ack()] + as_items(events))
    rig = Rig(feed)
    rig.poll()
    right = rig.sync.sides['R']
    feed.items = [('camera', 'L', 'lost', 'gone'), ('camera', 'L', 'back')]
    got = rig.poll()
    assert [g.what for g in got] == ['camera lost', 'camera back']
    assert rig.sync.sides['R'] is right and rig.sync.sides['L'].clock.line is None
    assert ('stop',) not in feed.commands         # it waits for its frames, then asks for a mark


def test_a_rebooted_controller_starts_everything_over():
    s, events = stream(200)
    feed = FakeFeed([ack()] + as_items(events) + [imu('GYRO', 9_000_000, 1)])
    rig = Rig(feed)
    rig.poll()
    feed.stats['restarts'] = 1
    feed.items = [ack(), imu('GYRO', 2000, 1)]        # a new boot: its clock starts near zero
    got = rig.poll()
    assert got[0] == Notice('controller restart') and rig.sync.sides['L'].clock.line is None
    assert [g.time_us for g in got if isinstance(g, Sample)] == [2000]


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def back_on_the_bus(rig, feed):
    s, events = stream(200)
    feed.items = [ack()] + as_items(events)
    rig.poll()
    feed.items = [('camera', 'L', 'lost', 'gone'), ('camera', 'L', 'back')]
    rig.poll()


def test_a_camera_back_on_the_bus_asks_for_a_mark_once_its_frames_flow_not_a_new_stream():
    # A new stream restarts both sensors and costs the camera that never left its frames.
    feed = FakeFeed()
    rig = Rig(feed, clock=Clock())
    back_on_the_bus(rig, feed)
    assert ('stop',) not in feed.commands and feed.commands[-1:] != [('write', f'MARK {REQUEST} 12492')]
    feed.items = [('frame', 'L', 0, 5, b'x')]
    rig.poll()
    assert feed.commands[-1] == ('write', f'MARK {REQUEST} 12492') and ('stop',) not in feed.commands


def test_a_mark_the_controller_cannot_make_falls_back_to_a_new_stream():
    for answer in ('mark_unavailable', 'mark_lost', 'invalid_command'):     # the last: firmware before 1.8.0
        feed = FakeFeed()
        rig = Rig(feed, clock=Clock())
        back_on_the_bus(rig, feed)
        feed.items = [('frame', 'L', 0, 5, b'x'), ('record', Record(1, 9, 'ERROR', (answer,)))]
        rig.poll()
        assert feed.commands[-2:] == [('stop',), ('stream', REQUEST, 8328, 3200, 4, 10)], answer


def test_a_mark_never_seen_falls_back_to_a_new_stream():
    feed, clock = FakeFeed(), Clock()
    rig = Rig(feed, clock=clock)
    back_on_the_bus(rig, feed)
    feed.items = [('frame', 'L', 0, 5, b'x')]
    rig.poll()
    clock.now = 0.9
    rig.poll()
    assert ('stop',) not in feed.commands
    clock.now = 1.1
    rig.poll()
    assert feed.commands[-2:] == [('stop',), ('stream', REQUEST, 8328, 3200, 4, 10)]


def test_a_returning_camera_locks_on_one_marked_gap_while_the_other_keeps_every_pair():
    import random
    from test_sync import pts_of
    from durbin.stereo import PTS_TICKS_PER_US
    rng = random.Random(3)
    period, n, gone, back, marked = 8328.0, 900, range(300, 420), 420, 426   # marked 4 pulses after it is asked
    times, t = [], 1_000_000.0
    for i, gap in enumerate([33333.0, 36460.0] + [period] * (n - 2)):
        times.append(t)
        t += 12492.0 if i == marked else gap
    events = []
    for side, offset in (('L', -5_000_000.0), ('R', -7_000_000.0)):
        if side == 'L':
            offset = -9_000_000.0          # its clock restarted while it was off the bus
        for i, (st, p) in enumerate(zip(times, pts_of(times, offset))):
            events.append((st + rng.uniform(0, 4000), 'strobe', side, st))
            if not (side == 'L' and i in gone):
                p = p if side == 'R' or i < back else pts_of([st], -9_000_000.0)[0]
                p = pts_of([st], -5_000_000.0)[0] if side == 'L' and i < back else p
                events.append((st + 3000 + rng.uniform(0, 4000), 'frame', side, int(round(p * PTS_TICKS_PER_US)) % 2**32))
    events.sort()
    items, done = [ack()], False
    for when, kind, side, value in events:
        if not done and kind == 'frame' and side == 'L' and when > times[back - 1] + 3000:
            items += [('camera', 'L', 'lost', 'gone'), ('camera', 'L', 'back')]
            done = True
        items += as_items([(kind, side, value)])
    feed = FakeFeed()
    rig = Rig(feed, clock=Clock())
    pairs = []
    for item in items:
        feed.items = [item]
        pairs += [g for g in rig.poll() if isinstance(g, Pair)]
        if item[0] == 'record' and item[1].kind == 'EDGE' and item[1].fields[0] == 'R' and float(item[1].fields[2]) == times[marked + 1]:
            feed.items = [('record', Record(1, 0, 'EVENT', ('mark', str(REQUEST), str(int(times[marked + 1])))))]
            rig.poll()
    assert ('stop',) not in feed.commands and ('write', f'MARK {REQUEST} 12492') in feed.commands
    paired = {round(p.time_us) for p in pairs}
    after = [round(x) for x in times[marked + 60:n - 20]]
    assert all(x in paired for x in after), 'the returning camera did not lock on the mark'
    assert not paired - {round(x) for x in times}
