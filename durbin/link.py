"""The host's link to the controller, kept alive across a USB drop or a restart.

The controller's USB link to the vehicle computer can drop and come back without
the controller restarting (docs/findings.md, Defects). A trigger stream lives on a
750 ms lease that the host renews, so a drop with nobody to reopen the port ends
the stream and the cameras go dark. This reopens the port, renews the lease, and
asks for the stream again after a drop or after the controller restarts.

A controller that goes silent with USB still up (seen once, firmware 1.3.0) is
caught too: a stream sends edges at 30 Hz or faster, so a second with no record
while one is wanted is a fault. The link resets the controller through the
serial bridge's RTS line and reopens the port; the new boot gets the stream
again. Idle, the controller has nothing to say, so quiet then is not a fault.
A STREAM refused while the last stream drains is sent again when the controller
says the drain is done (`DONE pulse_train`), or after 50 ms, never left for the
one-second watchdog.
A stream the controller ends itself, because an edge or a line was lost during
it, is announced (firmware 1.7.0) and asked for again at once. Records alone do
not prove a stream: the inertial unit talks without one. A second with records
but no trigger edge gets the stream asked again, and a second more a reset.

`open_port` returns an object with read(n), write(data) and close(), such as
`serial.Serial`; the clock is injectable so the behaviour is tested without
hardware.
"""
import time

from durbin.protocol import parse_line

KEEP_EVERY_S = 0.25      # three renewals inside the controller's 750 ms lease
REOPEN_EVERY_S = 0.5
REASK_AFTER_S = 0.3      # a reconnected controller that says nothing is asked anyway
REFUSED_RETRY_S = 0.05   # a STREAM refused while the last stream drains; DONE usually comes first
SILENT_S = 1.0           # the slowest stream (35 000 us) sends about 120 records a second


def rts_reset(port) -> None:
    """Reset the controller the way its serial bridge allows: RTS high, then low."""
    port.dtr = False
    port.rts = True
    time.sleep(0.1)
    port.rts = False


class Link:
    def __init__(self, open_port, clock=time.monotonic, reset=rts_reset):
        self._open, self._clock, self._reset = open_port, clock, reset
        self._port, self._buffer, self._boot = None, b'', None
        self._wanted, self._request = None, None   # the STREAM line to keep alive
        self._kept = self._tried = self._heard = -1e9
        self._reask_at = None          # after a reconnect: ask once, on the first record
        self._flowing = -1e9           # last trigger edge: proof the stream itself runs
        self._dead_asked = False
        self._refused_at = None        # the controller refused our STREAM: ask again when the old one ends
        self.drops = self.reconnects = self.restarts = self.silences = self.restreams = self.refusals = 0
        self._connect()

    def _connect(self) -> bool:
        self._tried = self._clock()
        try:
            self._port = self._open()
        except OSError:
            self._port = None
            return False
        self._buffer = b''
        return True

    def _send(self, text: str) -> None:
        if self._port is None:
            return
        try:
            self._port.write(text.encode() + b'\n')
        except OSError:
            self._lost()

    def _lost(self, count=True) -> None:
        self.drops += count
        try:
            if self._port is not None:
                self._port.close()
        except OSError:
            pass
        self._port = None

    def stream(self, request, period_us, high_us, slow=None, fast=None) -> None:
        """Ask for a trigger stream, and keep asking for it until stop()."""
        words = [request, period_us, high_us] + ([slow, fast] if slow is not None else [])
        self._request = request
        self._wanted = 'STREAM ' + ' '.join(str(w) for w in words)
        self._send(self._wanted)
        self._kept = self._heard = self._flowing = self._clock()
        self._dead_asked = False

    def stop(self) -> None:
        self._refused_at = None
        if self._wanted is not None:
            self._wanted = None
            self._send(f'STOP {self._request}')

    def write(self, text: str) -> None:
        """Any other command, as one line."""
        self._send(text)

    def poll(self, size: int = 16384):
        """Read what has arrived; return its whole records. Never raises on a drop."""
        now = self._clock()
        if self._port is None:
            if now - self._tried < REOPEN_EVERY_S or not self._connect():
                return []
            self.reconnects += 1
            if self._wanted is not None:
                # Ask once the controller speaks: a reset one is still booting, and
                # asking now and again on its first record draws a refusal.
                self._reask_at = self._heard = self._flowing = now
        if self._wanted is not None and self._reask_at is None and now - self._kept >= KEEP_EVERY_S:
            self._send(f'KEEP {self._request}')
            self._kept = now
        if self._refused_at is not None and now - self._refused_at >= REFUSED_RETRY_S:
            self._ask_again(now)
        if self._port is None:
            return []
        try:
            chunk = self._port.read(size)
        except OSError:
            self._lost()
            return []
        self._buffer += chunk
        lines = self._buffer.split(b'\n')
        self._buffer = lines.pop()
        records = [r for r in map(parse_line, lines) if r]
        if records:
            self._heard = now
        elif self._wanted is not None and now - self._heard >= SILENT_S:
            # Checked after the read: a host that stalled reads what waited first.
            self._silent(now)
            return []
        if any(r.kind == 'EDGE' and r.fields[:1] == ('T',) for r in records):
            self._flowing, self._dead_asked = now, False
        elif self._wanted is not None and self._reask_at is None and now - self._flowing >= SILENT_S:
            # The controller talks (the inertial unit) but no trigger edge comes:
            # the stream died and its end was not heard. Ask again; if that does
            # not bring it back within another second, reset.
            if self._dead_asked:
                self._silent(now)
                return records
            self._dead_asked, self._flowing, self._kept = True, now, now
            self.restreams += 1
            self._send(self._wanted)
        reasked = False
        if self._reask_at is not None and (records or now - self._reask_at >= REASK_AFTER_S):
            self._reask_at = None
            if self._wanted is not None:
                self._send(self._wanted)
                self._kept, reasked = now, True
        for record in records:
            if self._boot is not None and record.boot != self._boot:
                # A new boot has no stream: the lease died with the old one.
                self.restarts += 1
                if self._wanted is not None and not reasked:
                    self._send(self._wanted)
                    self._kept = now
            self._boot = record.boot
            if record.kind == 'ERROR' and record.fields[:1] == ('stream_unavailable',) and self._wanted is not None:
                # A STOP then a STREAM: the old stream drains to its period's end first, and
                # a trigger left idle that long powers the sensors down (findings.md).
                self.refusals += 1
                self._refused_at = now
            elif self._refused_at is not None and record.kind == 'DONE' and record.fields[:1] == ('pulse_train',):
                # The old stream's edges are all out: the first moment a STREAM is accepted.
                self._ask_again(now)
            if (record.kind == 'EVENT' and self._wanted is not None and len(record.fields) >= 3
                    and record.fields[0] == 'stream_end' and record.fields[1] == str(self._request)
                    and record.fields[2] != 'stop'):
                # The controller ended the stream itself (firmware 1.7.0): ask again now.
                self.restreams += 1
                self._send(self._wanted)
                self._kept = self._flowing = now
        return records

    def _ask_again(self, now) -> None:
        self._refused_at = None
        if self._wanted is not None:
            self._send(self._wanted)
            self._kept = self._flowing = now

    def _silent(self, now) -> None:
        self.silences += 1
        self._heard = self._tried = self._flowing = now
        self._dead_asked = False
        try:
            self._reset(self._port)
        except (OSError, AttributeError):
            pass
        self._lost(count=False)
