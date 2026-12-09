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


def test_a_camera_back_on_the_bus_relocks_alone_on_a_new_stream():
    s, events = stream(200)
    feed = FakeFeed([ack()] + as_items(events))
    rig = Rig(feed)
    rig.poll()
    right = rig.sync.sides['R']
    feed.items = [('camera', 'L', 'lost', 'gone'), ('camera', 'L', 'back')]
    got = rig.poll()
    assert [g.what for g in got] == ['camera lost', 'camera back']
    assert rig.sync.sides['R'] is right and rig.sync.sides['L'].clock.line is None
    assert feed.commands[-2:] == [('stop',), ('stream', REQUEST, 8328, 3200, 4, 10)]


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
