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
