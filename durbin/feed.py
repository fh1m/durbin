"""Every USB device drained by its own thread, so a slow consumer never starves the hardware.

Measured on Kutum (docs/findings.md, *Starving the host*): a capture loop held
65 ms in every 75 makes the controller end its trigger stream (`tx_drop`: its
USB serial buffer overflowed) and makes each camera bridge restart its sensor,
which then exposes once with no strobe. Both are the hardware protecting
itself from a host that stopped reading. Here the link and each camera are read
by a thread of their own, all the time; what they read waits in one queue, in
arrival order, until the consumer takes it. A consumer that falls behind costs
memory, not exposures. Frames beyond `max_frames` per camera are dropped and
counted (the sync then names them lost); records from the link are never dropped.
A camera that leaves the bus is reported ('camera', side, 'lost', why) and, given a
`reopen` factory, brought back with its set-up and reported ('camera', side, 'back').
"""
import os
import queue
import threading
import time

MAX_FRAMES = 240            # per camera: two seconds at 120 Hz
# Real-time, below Mongla's board manager (SCHED_FIFO 10, mongla_runtime/realtime.py): the
# vehicle's heartbeat first, then the eyes, then everything else. Kutum permits rtprio 20
# to the dialout group (kutum/system/limits/99-mongla-realtime.conf).
CAPTURE_PRIORITY = 5


class Feed:
    def __init__(self, link, cameras, max_frames=MAX_FRAMES, idle_s=0.001, reopen=None, retry_s=0.2):
        self.link, self.cameras = link, dict(cameras)
        self.reopen, self.retry_s = reopen or {}, retry_s
        self.max_frames, self.idle_s = max_frames, idle_s
        self.dropped = {side: 0 for side in cameras}
        self._held = {side: 0 for side in cameras}
        self._held_lock = threading.Lock()
        self._link_lock = threading.Lock()
        self._queue = queue.Queue()
        self._running = True
        self._threads = [threading.Thread(target=self._read_link, daemon=True, name='feed-link')]
        self._threads += [threading.Thread(target=self._read_camera, args=(side,), daemon=True, name=f'feed-{side}')
                          for side in cameras]
        for thread in self._threads:
            thread.start()

    def command(self, method, *args):
        """Call a Link method (stream, stop, write) between two of the reader's polls."""
        with self._link_lock:
            return getattr(self.link, method)(*args)

    def take(self, timeout=0.01):
        """Everything waiting, in arrival order: ('record', r, host_us) and ('frame', side, sequence, pts, data).

        host_us is the host's monotonic clock when the record was read off the link, so a host
        event can be placed on the controller clock however late the record is taken.
        """
        out = []
        try:
            out.append(self._queue.get(timeout=timeout))
            while True:
                out.append(self._queue.get_nowait())
        except queue.Empty:
            pass
        with self._held_lock:
            for item in out:
                if item[0] == 'frame':
                    self._held[item[1]] -= 1
        return out

    def close(self):
        self._running = False
        for thread in self._threads:
            thread.join(timeout=1.0)

    def _read_link(self):
        while self._running:
            with self._link_lock:
                records = self.link.poll()
            arrived = time.monotonic() * 1e6
            for record in records:
                self._queue.put(('record', record, arrived))
            if not records:
                time.sleep(self.idle_s)

    def _read_camera(self, side):
        while self._running:
            try:
                got = self.cameras[side].read(timeout=0.05)
            except OSError as error:
                # The camera left the bus (a cable, a power dip, an unbind). Say so, then bring
                # it back with its whole set-up: its clock may have restarted, which is the
                # consumer's to handle (the 'back' event), never a frame to guess about.
                self._queue.put(('camera', side, 'lost', str(error)))
                try:
                    self.cameras[side].close()
                except OSError:
                    pass
                if side not in self.reopen or not self._bring_back(side):
                    return
                self._queue.put(('camera', side, 'back'))
                continue
            for sequence, pts, data in got:
                with self._held_lock:
                    if self._held[side] >= self.max_frames:
                        self.dropped[side] += 1
                        continue
                    self._held[side] += 1
                self._queue.put(('frame', side, sequence, pts, data))

    def _bring_back(self, side):
        while self._running:
            try:
                self.cameras[side] = self.reopen[side]()
                return True
            except OSError:
                time.sleep(self.retry_s)
            except Exception as error:      # a defect, not an absent camera: say so and stop trying
                self._queue.put(('camera', side, 'failed', repr(error)))
                return False
        return False


class CaptureProcess:
    """The Feed in a process of its own: the consumer's interpreter lock cannot reach the devices.

    Measured on Kutum: a consumer holding the lock 65 ms in every 75 cost the threaded
    Feed 174 and 185 frames in 10 s (the readers could not requeue buffers in time),
    however the cores were loaded. Forked here, the devices already opened by the
    parent are read by a child that does nothing else. The parent must not touch the
    link or the cameras until close(); it reaches the link through command().
    """

    STATS = ('drops', 'reconnects', 'restarts', 'silences', 'restreams', 'refusals')

    def __init__(self, link, cameras, max_frames=MAX_FRAMES, reopen=None):
        import multiprocessing as mp
        self._reopen = reopen
        context = mp.get_context('fork')
        self._out, self._commands = context.Queue(), context.Queue()
        self._in_flight = context.Value('i', 0)
        self._dropped = context.Array('i', len(cameras))
        self._unpaired = context.Array('i', len(cameras))
        self._sides = list(cameras)
        self.max_frames = max_frames
        self.stats = {name: 0 for name in self.STATS}
        self.realtime = None
        self._parent = os.getpid()      # taken before the fork: a parent killed at once is still seen
        self._child = context.Process(target=self._run, args=(link, cameras), daemon=True, name='durbin-capture')
        self._child.start()

    @property
    def dropped(self):
        return {side: self._dropped[i] for i, side in enumerate(self._sides)}

    @property
    def unpaired(self):
        """Frames each camera delivered with no metadata buffer to name them, counted where they are read."""
        return {side: self._unpaired[i] for i, side in enumerate(self._sides)}

    def command(self, method, *args):
        self._commands.put((method, args))

    def take(self, timeout=0.01):
        out = []
        try:
            out.append(self._out.get(timeout=timeout))
            while True:
                out.append(self._out.get_nowait())
        except queue.Empty:
            pass
        items = []
        for item in out:
            if item[0] == 'stats':
                self.stats.update(item[1])
            elif item[0] == 'realtime':
                self.realtime = item[1]
            else:
                if item[0] == 'frame':
                    with self._in_flight.get_lock():
                        self._in_flight.value -= 1
                items.append(item)
        return items

    def close(self):
        self._commands.put(None)
        self._child.join(timeout=3.0)
        if self._child.is_alive():
            self._child.terminate()

    def _run(self, link, cameras):
        try:
            os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(CAPTURE_PRIORITY))
            self._out.put(('realtime', True))
        except (PermissionError, OSError, AttributeError):
            self._out.put(('realtime', False))
        feed = Feed(link, cameras, max_frames=10 * self.max_frames, reopen=self._reopen)
        seen, counted = None, {side: [None, 0, 0] for side in self._sides}   # camera, its count, earlier cameras'

        def release():
            feed.close()
            for camera in feed.cameras.values():
                try:
                    camera.close()
                except OSError:
                    pass

        while True:
            # A parent killed outright never sends the closing command. Measured on Kutum: the
            # orphan went on holding all four video nodes, and the next run could not open them.
            # Nothing reads its queue now, so it exits without waiting to flush it.
            if os.getppid() != self._parent:
                release()
                os._exit(0)
            try:
                while True:
                    command = self._commands.get_nowait()
                    if command is None:
                        release()
                        self._out.put(('stats', {n: getattr(link, n, 0) for n in self.STATS}))
                        return
                    feed.command(command[0], *command[1])
            except queue.Empty:
                pass
            for item in feed.take(timeout=0.002):
                if item[0] == 'frame':
                    with self._in_flight.get_lock():
                        full = self._in_flight.value >= self.max_frames * len(cameras)
                        if not full:
                            self._in_flight.value += 1
                    if full:
                        self._dropped[self._sides.index(item[1])] += 1
                        continue
                self._out.put(item)
            for i, side in enumerate(self._sides):
                camera, c = feed.cameras[side], counted[side]
                if camera is not c[0]:
                    c[0], c[2] = camera, c[2] + c[1]
                c[1] = getattr(getattr(camera, 'pairer', None), 'unpaired', 0)
                self._unpaired[i] = c[1] + c[2]
            now = tuple(getattr(link, n, 0) for n in self.STATS)
            if now != seen:
                seen = now
                self._out.put(('stats', dict(zip(self.STATS, now))))
