"""The host's link to the controller, kept alive across a USB drop or a restart.

The controller's USB link to the vehicle computer can drop and come back without
the controller restarting (docs/findings.md, Defects). A trigger stream lives on a
750 ms lease that the host renews, so a drop with nobody to reopen the port ends
the stream and the cameras go dark. This reopens the port, renews the lease, and
asks for the stream again after a drop or after the controller restarts.

`open_port` returns an object with read(n), write(data) and close(), such as
`serial.Serial`; the clock is injectable so the behaviour is tested without
hardware.
"""
import time

from durbin.protocol import parse_line

KEEP_EVERY_S = 0.25      # three renewals inside the controller's 750 ms lease
REOPEN_EVERY_S = 0.5


class Link:
    def __init__(self, open_port, clock=time.monotonic):
        self._open, self._clock = open_port, clock
        self._port, self._buffer, self._boot = None, b'', None
        self._wanted = None            # the STREAM line to keep alive, or None
        self._kept = self._tried = -1e9
        self.drops = self.reconnects = self.restarts = 0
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

    def _lost(self) -> None:
        self.drops += 1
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
        self._kept = self._clock()

    def stop(self) -> None:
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
                self._send(self._wanted)
                self._kept = now
        if self._wanted is not None and now - self._kept >= KEEP_EVERY_S:
            self._send(f'KEEP {self._request}')
            self._kept = now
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
        for record in records:
            if self._boot is not None and record.boot != self._boot:
                # A new boot has no stream: the lease died with the old one.
                self.restarts += 1
                if self._wanted is not None:
                    self._send(self._wanted)
                    self._kept = now
            self._boot = record.boot
        return records
