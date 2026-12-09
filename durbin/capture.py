"""Frames straight from V4L2, each with its sequence number and its camera's PTS.

OpenCV hides both. The sequence number says which frame the driver delivered;
the PTS, in the UVC payload header the driver exposes on the camera's metadata
node, is the camera's own 48 MHz clock at the exposure, which `durbin.sync`
puts on the controller's clock. Video and metadata buffers are paired by
sequence number and nothing else.

Standard library only: `ioctl`, `mmap`, `select`. The layout is the 64-bit
kernel's (Kutum is aarch64); the codes are checked in tests/test_capture.py.
"""
import fcntl
import mmap
import os
import re
import select
import struct
from collections import OrderedDict

BUFFER_SIZE = 88                 # struct v4l2_buffer on a 64-bit kernel
CAPTURE, META_CAPTURE, MMAP = 1, 13, 1
PTS_TICKS_PER_US = 48.0          # the DECXIN's clock, measured 2026-12-09


def _ioc(direction, number, size):
    return (direction << 30) | (size << 16) | (ord('V') << 8) | number


VIDIOC_REQBUFS = _ioc(3, 8, 20)
VIDIOC_QUERYBUF = _ioc(3, 9, BUFFER_SIZE)
VIDIOC_QBUF = _ioc(3, 15, BUFFER_SIZE)
VIDIOC_DQBUF = _ioc(3, 17, BUFFER_SIZE)
VIDIOC_STREAMON = _ioc(1, 18, 4)
VIDIOC_STREAMOFF = _ioc(1, 19, 4)
VIDIOC_S_CTRL = _ioc(3, 28, 8)


def first_pts(data):
    """The PTS of the first payload header that carries one, or None.

    Each entry: u64 host ns, u16 USB frame, then the header as sent, whose
    first byte is its length and second its flags (0x04 PTS, 0x08 SCR).
    """
    i = 0
    while i + 12 <= len(data):
        length, flags = data[i + 10], data[i + 11]
        if length < 2 or i + 10 + length > len(data):
            return None
        if flags & 0x04 and length >= 6:
            return struct.unpack_from('<I', data, i + 12)[0]
        i += 10 + length
    return None


def unpack_buffer(raw):
    """(index, bytes used, sequence) of a dequeued struct v4l2_buffer."""
    index, _, used = struct.unpack_from('<III', raw, 0)
    return index, used, struct.unpack_from('<I', raw, 56)[0]


class Pairer:
    """Joins a frame to its metadata by sequence number; a side left alone is dropped."""

    def __init__(self, keep=8):
        self.keep, self.unpaired = keep, 0
        self._video, self._meta = OrderedDict(), OrderedDict()

    def _hold(self, store, sequence, value):
        store[sequence] = value
        while len(store) > self.keep:
            store.popitem(last=False)
            self.unpaired += 1

    def video(self, sequence, data):
        if sequence in self._meta:
            return sequence, self._meta.pop(sequence), data
        self._hold(self._video, sequence, data)
        return None

    def meta(self, sequence, pts):
        if sequence in self._video:
            return sequence, pts, self._video.pop(sequence)
        self._hold(self._meta, sequence, pts)
        return None


def metadata_node(video_path):
    """uvcvideo registers a camera's metadata node right after its video node."""
    real = os.path.realpath(video_path)
    found = re.search(r'(\d+)$', real)
    if found is None:
        # A udev link whose camera is off the bus resolves to itself: the camera is missing.
        raise FileNotFoundError(2, 'no video node behind this path', video_path)
    number = int(found[1])
    return re.sub(r'\d+$', str(number + 1), real)


class Camera:
    """One camera's video and metadata nodes, streamed together."""

    def __init__(self, video_path, buffers=4):
        self.pairer = Pairer()
        self._fds, self._maps = {}, {}
        for kind, path in ((CAPTURE, os.path.realpath(video_path)), (META_CAPTURE, metadata_node(video_path))):
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
            self._fds[kind] = fd
            request = bytearray(struct.pack('<IIIIB3x', buffers, kind, MMAP, 0, 0))
            fcntl.ioctl(fd, VIDIOC_REQBUFS, request)
            maps = []
            for index in range(struct.unpack_from('<I', request, 0)[0]):
                raw = self._buffer(kind, index)
                fcntl.ioctl(fd, VIDIOC_QUERYBUF, raw)
                offset, length = struct.unpack_from('<I', raw, 64)[0], struct.unpack_from('<I', raw, 72)[0]
                maps.append(mmap.mmap(fd, length, mmap.MAP_SHARED, mmap.PROT_READ, offset=offset))
                fcntl.ioctl(fd, VIDIOC_QBUF, raw)
            self._maps[kind] = maps

    @staticmethod
    def _buffer(kind, index=0):
        raw = bytearray(BUFFER_SIZE)
        struct.pack_into('<II', raw, 0, index, kind)
        struct.pack_into('<I', raw, 60, MMAP)
        return raw

    def control(self, control_id, value):
        fcntl.ioctl(self._fds[CAPTURE], VIDIOC_S_CTRL, struct.pack('<Ii', control_id, value))

    def start(self):
        for kind in (META_CAPTURE, CAPTURE):
            fcntl.ioctl(self._fds[kind], VIDIOC_STREAMON, struct.pack('<I', kind))

    def fileno_list(self):
        return list(self._fds.values())

    def read(self, timeout=0.05):
        """Every frame that arrived: (sequence, pts in us of the camera clock, JPEG bytes)."""
        ready, _, _ = select.select(self.fileno_list(), [], [], timeout)
        out = []
        for kind, fd in self._fds.items():
            if fd not in ready:
                continue
            while True:
                raw = self._buffer(kind)
                try:
                    fcntl.ioctl(fd, VIDIOC_DQBUF, raw)
                except BlockingIOError:
                    break
                index, used, sequence = unpack_buffer(raw)
                data = self._maps[kind][index][:used]
                fcntl.ioctl(fd, VIDIOC_QBUF, raw)
                if kind == CAPTURE:
                    joined = self.pairer.video(sequence, data)
                else:
                    pts = first_pts(data)
                    joined = None if pts is None else self.pairer.meta(sequence, pts)
                if joined:
                    out.append(joined)
        return out

    def close(self):
        for kind, fd in self._fds.items():
            try:
                fcntl.ioctl(fd, VIDIOC_STREAMOFF, struct.pack('<I', kind))
            except OSError:
                pass
            for m in self._maps.get(kind, []):
                m.close()
            os.close(fd)
