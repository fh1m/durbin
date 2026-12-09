"""A consumer that stops taking must not stop the devices being read."""
import threading
import time

from durbin.feed import CaptureProcess, Feed


class FakeLink:
    """Produces a record every poll while streaming; counts polls the way a USB buffer would fill."""

    def __init__(self):
        self.n, self.sent, self.polled = 0, [], 0
        self._lock = threading.Lock()

    def poll(self):
        self.polled += 1
        time.sleep(0.0005)
        self.n += 1
        return [('edge', self.n)]

    def stream(self, *words):
        self.sent.append(('stream',) + words)


class FakeCamera:
    def __init__(self, period_s=0.002):
        self.period_s, self.sequence = period_s, 0

    def read(self, timeout=0.05):
        time.sleep(self.period_s)
        self.sequence += 1
        return [(self.sequence, self.sequence * 100, b'jpeg')]

    def close(self):
        pass


def run(feed, seconds, starve_s=0.0):
    got, end = [], time.monotonic() + seconds
    while time.monotonic() < end:
        got += feed.take(timeout=0.01)
        time.sleep(starve_s)
    feed.close()
    got += feed.take(timeout=0.01)
    return got


def test_a_starved_consumer_still_gets_every_record_and_frame_in_order():
    link, cameras = FakeLink(), {'L': FakeCamera(), 'R': FakeCamera()}
    feed = Feed(link, cameras, max_frames=10_000)
    got = run(feed, 0.6, starve_s=0.1)       # the consumer sleeps 100 ms between takes
    edges = [item[1][1] for item in got if item[0] == 'record']
    assert edges == list(range(1, link.n + 1)), 'a record was lost or reordered'
    assert link.polled > 300, f'the link was polled only {link.polled} times: the consumer stalled it'
    for side, camera in cameras.items():
        seqs = [item[2] for item in got if item[0] == 'frame' and item[1] == side]
        assert seqs == list(range(1, camera.sequence + 1))
    assert feed.dropped == {'L': 0, 'R': 0}


def test_frames_past_the_cap_are_dropped_and_counted_never_records():
    link, cameras = FakeLink(), {'L': FakeCamera(0.001), 'R': FakeCamera(0.001)}
    feed = Feed(link, cameras, max_frames=20)
    time.sleep(0.3)                          # nobody takes
    first = feed.take(timeout=0.01)
    for side in cameras:
        assert len([i for i in first if i[0] == 'frame' and i[1] == side]) <= 20
    got = first + run(feed, 0.01)
    for side, camera in cameras.items():
        kept = [item[2] for item in got if item[0] == 'frame' and item[1] == side]
        assert feed.dropped[side] > 0 and len(kept) + feed.dropped[side] == camera.sequence
    edges = [item[1][1] for item in got if item[0] == 'record']
    assert edges == list(range(1, link.n + 1))


def test_a_command_reaches_the_link_between_polls():
    link = FakeLink()
    feed = Feed(link, {})
    feed.command('stream', 61, 8328, 3200)
    feed.close()
    assert link.sent == [('stream', 61, 8328, 3200)]


class GreedyCamera:
    """A frame every 2 ms that needs the interpreter lock six times, as a V4L2 read does
    (select, two ioctls, a slice, the pairer); its PTS is the time it was made, in us."""

    def __init__(self):
        self.sequence = 0

    def read(self, timeout=0.05):
        time.sleep(0.002)
        for _ in range(6):
            time.sleep(0)                 # give up the lock and take it again
        self.sequence += 1
        return [(self.sequence, int(time.monotonic() * 1e6), b'jpeg')]

    def close(self):
        pass


def worst_gap_ms_under_a_greedy_consumer(make_feed):
    feed = make_feed(FakeLink(), {'L': GreedyCamera()})
    got, end = [], time.monotonic() + 1.5
    while time.monotonic() < end:
        got += feed.take(timeout=0.01)
        spin = time.monotonic() + 0.1
        while time.monotonic() < spin:    # pure Python: holds the lock
            pass
    feed.close()
    made = [item[3] for item in got if item[0] == 'frame']
    assert len(made) >= 2, 'nothing to measure a gap between'
    return max(b - a for a, b in zip(made, made[1:])) / 1000.0, len(made)


def test_a_consumer_holding_the_interpreter_lock_cannot_stall_the_capture_process():
    worst, made = worst_gap_ms_under_a_greedy_consumer(CaptureProcess)
    # a frame every ~2 ms for 1.5 s is ~700; a stalled producer makes a fraction of that
    assert worst < 15.0 and made > 200, (worst, made)


def test_the_thread_feed_alone_is_stalled_by_such_a_consumer():
    # The measurement CaptureProcess exists for: in the consumer's interpreter the readers wait.
    worst, made = worst_gap_ms_under_a_greedy_consumer(Feed)
    assert worst > 15.0, (worst, made)      # fewer frames made is more of the same evidence


class DroppingCamera(FakeCamera):
    """Fails like a camera pulled off the bus after `fail_after` frames."""

    def __init__(self, fail_after):
        super().__init__(0.001)
        self.fail_after, self.closed = fail_after, False

    def read(self, timeout=0.05):
        if self.sequence >= self.fail_after:
            raise OSError(19, 'No such device')
        return super().read(timeout)

    def close(self):
        self.closed = True


def test_a_camera_that_leaves_the_bus_is_reported_and_brought_back_with_its_set_up():
    tries = []

    def reopen():
        tries.append(time.monotonic())
        if len(tries) < 3:
            raise OSError(2, 'not back yet')
        return FakeCamera(0.001)

    first = DroppingCamera(fail_after=20)
    feed = Feed(FakeLink(), {'L': first, 'R': FakeCamera(0.001)}, reopen={'L': reopen}, retry_s=0.01)
    got = run(feed, 0.3)
    events = [item[1:3] for item in got if item[0] == 'camera']
    assert events == [('L', 'lost'), ('L', 'back')] and first.closed and len(tries) == 3
    lost_at = next(i for i, item in enumerate(got) if item[0] == 'camera' and item[2] == 'lost')
    back_at = next(i for i, item in enumerate(got) if item[0] == 'camera' and item[2] == 'back')
    left = [i for i, item in enumerate(got) if item[0] == 'frame' and item[1] == 'L']
    assert any(i < lost_at for i in left) and any(i > back_at for i in left)
    assert not any(lost_at < i < back_at for i in left)
    right = [item[2] for item in got if item[0] == 'frame' and item[1] == 'R']
    assert right == list(range(1, len(right) + 1)), 'the other camera was disturbed'


def test_without_a_factory_a_lost_camera_is_reported_and_its_reader_ends():
    feed = Feed(FakeLink(), {'L': DroppingCamera(fail_after=5)})
    got = run(feed, 0.1)
    assert [item[1:3] for item in got if item[0] == 'camera'] == [('L', 'lost')]


class PairingCamera(FakeCamera):
    """A camera whose metadata pairer has missed some frames, as durbin.capture.Camera counts them."""

    class pairer:
        unpaired = 0

    def read(self, timeout=0.05):
        got = super().read(timeout)
        if self.sequence == 10:
            self.pairer.unpaired = 3
        return got


def test_frames_without_metadata_are_counted_in_the_process_that_reads_them():
    camera = PairingCamera(0.001)
    feed = CaptureProcess(FakeLink(), {'L': camera})
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        feed.take(0.01)
    assert feed.unpaired == {'L': 3} and camera.pairer.unpaired == 0, 'the parent copy never reads a frame'
    feed.close()


def test_a_reopen_that_breaks_is_reported_never_silent():
    def reopen():
        raise TypeError('a defect')

    feed = Feed(FakeLink(), {'L': DroppingCamera(fail_after=5)}, reopen={'L': reopen}, retry_s=0.01)
    got = run(feed, 0.1)
    assert [item[1:3] for item in got if item[0] == 'camera'] == [('L', 'lost'), ('L', 'failed')]


ORPHAN = '''
import sys, time
sys.path.insert(0, %r)
sys.path.insert(0, %r)
from test_feed import FakeCamera, FakeLink
from durbin.feed import CaptureProcess
feed = CaptureProcess(FakeLink(), {'L': FakeCamera()})
print(feed._child.pid, flush=True)
time.sleep(60)
'''


def test_the_capture_process_ends_when_its_parent_is_killed():
    # Measured on Kutum: a killed run left its capture child holding all four video nodes,
    # so the next run could not open the cameras (EBUSY).
    import os
    import signal
    import subprocess
    import sys
    from pathlib import Path
    here = Path(__file__).resolve().parent
    parent = subprocess.Popen([sys.executable, '-c', ORPHAN % (str(here.parent), str(here))],
                              stdout=subprocess.PIPE, text=True)
    child = int(parent.stdout.readline())
    parent.send_signal(signal.SIGKILL)
    parent.wait()
    deadline = time.monotonic() + 3.0
    alive = True
    while alive and time.monotonic() < deadline:
        try:
            os.kill(child, 0)
            time.sleep(0.05)
        except ProcessLookupError:
            alive = False
    if alive:
        os.kill(child, signal.SIGKILL)
    assert not alive, 'the capture process outlived its parent'


def test_each_record_carries_the_host_time_it_arrived_not_the_time_it_was_taken():
    # Measured on Kutum: stamped when the consumer took them, controller lines placed a
    # sensor read up to a second wrong once the consumer fell behind.
    feed = CaptureProcess(FakeLink(), {'L': FakeCamera()})
    try:
        time.sleep(0.5)                       # the consumer is away
        taken_at = time.monotonic() * 1e6
        records = [item for item in feed.take(timeout=0.05) if item[0] == 'record']
    finally:
        feed.close()
    assert records and taken_at - records[0][2] > 300_000
    assert all(a[2] <= b[2] for a, b in zip(records, records[1:]))
