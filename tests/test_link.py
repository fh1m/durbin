"""The host link keeps a trigger stream alive across a USB drop or a restart.

Kutum, 2026-12-09: the controller dropped off USB and came back without
restarting; the stream's lease ran out with nobody to renew it, and the
cameras went dark until a person restarted the tool.
"""
from durbin.link import Link
from durbin.protocol import crc16


def line(boot, n, kind, *fields):
    body = ','.join(['D1', str(boot), str(n), kind, *map(str, fields)]).encode()
    return body + b',%04X\n' % crc16(body)


class Port:
    def __init__(self, chunks=(), fail_after=None):
        self.chunks, self.sent, self.reads, self.fail_after = list(chunks), [], 0, fail_after

    def read(self, n):
        self.reads += 1
        if self.fail_after is not None and self.reads > self.fail_after:
            raise OSError('device reports readiness to read but returned no data')
        return self.chunks.pop(0) if self.chunks else b''

    def write(self, data):
        self.sent.append(data)

    def close(self):
        pass


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_the_stream_is_asked_again_after_the_link_comes_back():
    first, second = Port([line(7, 1, 'ACK', 3)], fail_after=1), Port([line(7, 2, 'IMU', 0)])
    ports, clock = [first, second], Clock()
    link = Link(lambda: ports.pop(0), clock=clock)
    link.stream(3, 8328, 3200)
    assert link.poll()[0].kind == 'ACK'
    clock.t = 0.1
    assert link.poll() == [] and link.drops == 1
    clock.t = 1.0
    link.poll()
    assert link.reconnects == 1 and second.sent and second.sent[0].startswith(b'STREAM 3 8328 3200')


def test_a_restart_of_the_controller_asks_for_the_stream_again():
    port, clock = Port([line(7, 1, 'ACK', 3), line(9, 1, 'STATUS', 1)]), Clock()
    link = Link(lambda: port, clock=clock)
    link.stream(3, 8328, 3200)
    link.poll()
    link.poll()
    assert link.restarts == 1
    assert [s for s in port.sent if s.startswith(b'STREAM')] == [b'STREAM 3 8328 3200\n'] * 2


def test_the_lease_is_renewed_while_streaming_and_not_after_stop():
    port, clock = Port(), Clock()
    link = Link(lambda: port, clock=clock)
    link.stream(3, 8328, 3200, 4, 10)
    assert port.sent[-1] == b'STREAM 3 8328 3200 4 10\n'
    for t in (0.1, 0.3, 0.6):
        clock.t = t
        link.poll()
    assert port.sent.count(b'KEEP 3\n') == 2
    link.stop()
    clock.t = 2.0
    link.poll()
    assert port.sent[-1] == b'STOP 3\n'


class ResetPort(Port):
    def __init__(self, chunks=()):
        super().__init__(chunks)
        self.resets = 0


def test_a_silent_controller_is_reset_and_the_stream_asked_again():
    # Kutum, 2026-12-09: the controller sent nothing until a reset, with USB still up.
    silent, fresh, clock = ResetPort([line(7, 1, 'ACK', 3)]), Port([line(9, 1, 'STATUS', 1)]), Clock()
    ports = [silent, fresh]

    def reset(port):
        port.resets += 1

    link = Link(lambda: ports.pop(0), clock=clock, reset=reset)
    link.stream(3, 8328, 3200)
    link.poll()
    clock.t = 0.9
    link.poll()
    assert link.silences == 0, 'under a second of quiet is not a fault'
    clock.t = 1.05
    link.poll()
    assert link.silences == 1 and silent.resets == 1 and link.drops == 0
    clock.t = 1.6
    link.poll()
    assert fresh.sent and fresh.sent[0] == b'STREAM 3 8328 3200\n'


def test_silence_while_idle_is_not_a_fault():
    port, clock = ResetPort(), Clock()
    link = Link(lambda: port, clock=clock, reset=lambda p: setattr(p, 'resets', p.resets + 1))
    for t in (1.0, 5.0, 10.0):
        clock.t = t
        link.poll()
    assert link.silences == 0 and port.resets == 0


def test_a_new_stream_gets_a_full_second_before_it_counts_as_silent():
    port, clock = ResetPort(), Clock()
    link = Link(lambda: port, clock=clock, reset=lambda p: None)
    clock.t = 30.0
    link.stream(3, 8328, 3200)
    clock.t = 30.5
    link.poll()
    assert link.silences == 0


def test_a_controller_that_keeps_talking_is_never_reset():
    port, clock = ResetPort([line(7, n, 'EDGE', 'T', 1, n) for n in range(1, 40)]), Clock()
    link = Link(lambda: port, clock=clock, reset=lambda p: setattr(p, 'resets', p.resets + 1))
    link.stream(3, 8328, 3200)
    for step in range(1, 30):
        clock.t = step * 0.2
        assert link.poll()
    assert link.silences == 0 and port.resets == 0


def test_a_stream_the_controller_ended_itself_is_asked_again_at_once():
    # Firmware 1.7.0 ends a stream whose evidence broke (an edge or a line lost)
    # and says so; waiting out a silence and a reset would cost over a second dark.
    port, clock = ResetPort([line(7, 1, 'ACK', 3), line(7, 2, 'EVENT', 'stream_end', 3, 'edge_drop')]), Clock()
    link = Link(lambda: port, clock=clock, reset=lambda p: setattr(p, 'resets', p.resets + 1))
    link.stream(3, 8328, 3200)
    for t in (0.05, 0.1):
        clock.t = t
        link.poll()
    assert link.restreams == 1 and port.resets == 0
    assert [s for s in port.sent if s.startswith(b'STREAM')] == [b'STREAM 3 8328 3200\n'] * 2


def test_the_end_of_a_stream_the_host_stopped_is_not_asked_again():
    port, clock = ResetPort([line(7, 1, 'EVENT', 'stream_end', 3, 'stop')]), Clock()
    link = Link(lambda: port, clock=clock, reset=lambda p: None)
    link.stream(3, 8328, 3200)
    link.stop()
    link.poll()
    assert link.restreams == 0 and port.sent[-1] == b'STOP 3\n'


def test_a_new_boot_that_already_acknowledged_the_stream_is_not_asked_twice():
    # Kutum, firmware 1.7.0: after a reset the reconnect asked for the stream, the
    # new boot's first record was its ACK, and asking again drew stream_unavailable.
    first, second = Port([line(7, 1, 'ACK', 3)], fail_after=1), Port([line(9, 1, 'ACK', 3, 0, 8328, 3200)])
    ports, clock = [first, second], Clock()
    link = Link(lambda: ports.pop(0), clock=clock)
    link.stream(3, 8328, 3200)
    link.poll()
    clock.t = 0.1
    link.poll()
    clock.t = 1.0
    link.poll()
    clock.t = 1.1
    link.poll()
    assert link.restarts == 1
    assert [s for s in second.sent if s.startswith(b'STREAM')] == [b'STREAM 3 8328 3200\n']


def test_a_host_that_stalled_reads_what_waited_before_calling_it_silence():
    # The quiet was the host's own: the controller's records were in the buffer.
    port, clock = ResetPort([line(7, 1, 'ACK', 3), line(7, 2, 'EDGE', 'T', 1, 5)]), Clock()
    link = Link(lambda: port, clock=clock, reset=lambda p: setattr(p, 'resets', p.resets + 1))
    link.stream(3, 8328, 3200)
    link.poll()
    clock.t = 2.0
    assert link.poll() and link.silences == 0 and port.resets == 0


def test_a_dead_stream_on_a_talking_controller_is_asked_again_then_reset():
    # Kutum, firmware 1.7.0: the host stalled past the lease, the stream ended,
    # its end event was lost in the full buffer, and the inertial unit's records
    # kept the link looking alive for nine seconds with the cameras dark.
    imu = [line(7, n, 'IMU', 'A', 0, 0, 0) for n in range(2, 200)]
    port, clock = ResetPort([line(7, 1, 'ACK', 3)] + imu), Clock()
    link = Link(lambda: port, clock=clock, reset=lambda p: setattr(p, 'resets', p.resets + 1))
    link.stream(3, 8328, 3200)
    for step in range(1, 11):
        clock.t = step * 0.1
        link.poll()
    assert link.restreams == 1 and port.resets == 0
    assert [s for s in port.sent if s.startswith(b'STREAM')] == [b'STREAM 3 8328 3200\n'] * 2
    for step in range(11, 22):
        clock.t = step * 0.1
        link.poll()
    assert link.silences == 1 and port.resets == 1


def test_a_stream_refused_while_the_last_one_drains_is_asked_again_when_the_drain_is_done():
    """Kutum, 2026-12-09: STOP then STREAM; the controller refused the STREAM while the old
    stream drained, the trigger stayed idle a full second, and both sensors powered down."""
    port, clock = Port(), Clock()
    link = Link(lambda: port, clock=clock)
    link.stream(61, 8328, 3200)
    link.stop()
    link.stream(61, 8328, 3200)
    port.sent.clear()
    port.chunks = [line(5, 1, 'ERROR', 'stream_unavailable') + line(5, 2, 'EVENT', 'stream_end', 61, 'stop')]
    clock.t = 0.01
    link.poll()
    assert port.sent == [], 'the controller refuses a STREAM until its last edges are out'
    port.chunks = [line(5, 3, 'DONE', 'pulse_train')]
    clock.t = 0.015
    link.poll()
    assert port.sent == [b'STREAM 61 8328 3200\n'] and link.refusals == 1 and link.restreams == 0


def test_a_refusal_with_no_end_heard_is_asked_again_soon_not_after_a_second():
    port, clock = Port(), Clock()
    link = Link(lambda: port, clock=clock)
    link.stream(61, 8328, 3200)
    port.sent.clear()
    port.chunks = [line(5, 1, 'ERROR', 'stream_unavailable')]
    clock.t = 0.01
    link.poll()
    assert port.sent == []
    clock.t = 0.07
    link.poll()
    assert port.sent == [b'STREAM 61 8328 3200\n'] and link.restreams == 0


def test_a_refusal_after_stop_is_not_asked_again():
    port, clock = Port(), Clock()
    link = Link(lambda: port, clock=clock)
    link.stream(61, 8328, 3200)
    link.stop()
    port.sent.clear()
    port.chunks = [line(5, 1, 'ERROR', 'stream_unavailable')]
    for t in (0.01, 0.1, 0.5):
        clock.t = t
        link.poll()
    assert port.sent == []
