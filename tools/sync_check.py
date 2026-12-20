#!/usr/bin/env python3
"""Check that every frame of both cameras is named by its own exposure, live.

Puts both cameras in trigger mode, captures video and metadata straight from
V4L2 (`durbin.capture`) in a process of its own (`durbin.feed`), records the
controller's strobe edges through `durbin.link`, then locks each camera's clock
to its strobes and places every frame (`durbin.sync`). Fails if a lock is not
unique, if any frame lands on no strobe, if a placed frame's residual exceeds
5 us, if a left and a right frame are paired from different exposures, if the
controller ended its stream, if a line from it was lost, if an inertial sample
was skipped, late or out of order, if a sensor is not in trigger mode or the
two are configured differently, or if a sensor's own exposure count
(`durbin.bridge`) disagrees with the strobes sent. Lost frames are named by
their strobe, not failed: a lost frame that is named is the point.

No picture is kept or written anywhere.
"""
import argparse
import bisect
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from durbin.bridge import (FRAME_COUNT, FRAME_LENGTH, LINE_LENGTH, RESET_REGISTER, Sensor, count_delays,  # noqa: E402
                          frame_time_matches, frame_time_us, mismatched, triggered)
from durbin.capture import PTS_TICKS_PER_US, Camera  # noqa: E402
from durbin.cleanup import on_exit  # noqa: E402
from durbin.clock import ClockMap  # noqa: E402
from durbin.feed import CaptureProcess  # noqa: E402
from durbin.inertial import Inertial  # noqa: E402
from durbin.link import Link  # noqa: E402
from durbin.protocol import edge_of, lost_messages  # noqa: E402
from durbin.rig import REQUEST, Rig, Sample  # noqa: E402
from durbin.stereo import Pair  # noqa: E402
from durbin.sync import FrameClock, pair, unwrap32  # noqa: E402

CID_SHARPNESS = 0x0098091B       # the exact exposure word, in microseconds (findings.md)
RESIDUAL_BAR_US = 5.0
IMU_CLOCK_BAR_US = 500.0         # controller sample time against the sensor's own clock; measured worst 208 us
IMU_RAW = 'IMUCFG 5000 10000'    # the fused reports as before, plus raw reports carrying the sensor's clock
IMU_PLAIN = 'IMUCFG 5000 0'
COUNT_EVERY_S = 1.0              # many reads at many phases: what narrows the delay (findings.md)
# After a mark the count runs as if it began this many strobes before the long interval
# (findings.md: 19 marks on each sensor, one delay band, the same as a stream's).
MARK_RECOUNT = 2
# A restarted count is checked only by the reads after it, and one read bounds the delay to a
# window wider than a period, so a restart is followed by a burst of reads at many phases.
BURST_READS, BURST_EVERY_S = 20, 0.05
LOCK_FRAMES = 60
LOCK_WINDOW = 2000               # strobes a segment's lock may search: 17 s at 120 Hz, well past an anchor or a mark


def control(device, *settings):
    subprocess.run(['v4l2-ctl', '-d', device, *settings], check=False, capture_output=True)


def usb_device(device):
    """The camera's USB device in sysfs; found while the camera is there, since its video node leaves with it."""
    node = Path('/sys/class/video4linux') / Path(os.path.realpath(device)).name / 'device'
    return Path(os.path.realpath(node)).parent


def usb_authorize(usb, on):
    """Take a camera off the bus (0) or let it back (1): what a pulled cable does, undone by the next 1."""
    subprocess.run(['sudo', '-n', 'tee', str(usb / 'authorized')], input=f'{on}\n', text=True,
                   check=True, capture_output=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--left', default='/dev/mongla_cam_forward')
    ap.add_argument('--right', default='/dev/mongla_cam_forward_right')
    ap.add_argument('--seconds', type=float, default=60.0)
    ap.add_argument('--period-us', type=int, default=8328)
    ap.add_argument('--lock', default='4 10', help='the delay lock\'s two steps; "" for none')
    ap.add_argument('--exposure-us', type=int, default=1000)
    ap.add_argument('--discard', type=int, default=None,
                    help='throw away this left frame after capture: the check must name it as lost')
    ap.add_argument('--hide-from-live', type=int, default=None,
                    help='keep this left frame from the live pairer only: inside the first 60 it must '
                         'fail its lock, ask the stream again and lock on the new one')
    ap.add_argument('--starve', type=float, nargs=2, default=None, metavar=('FROM_S', 'TO_S'),
                    help='hold this loop 65 ms in every 75 between these seconds; the devices are read by '
                         'their own threads, so nothing may be lost, refused or restreamed')
    ap.add_argument('--drop-left', type=float, default=None, metavar='AT_S',
                    help='take the left camera off the bus for a second at this time: its lost frames must be '
                         'named, it must come back and lock again, and no pair may join different exposures')
    ap.add_argument('--mark-every', type=float, metavar='S',
                    help='ask the controller for a mark every S seconds, as a returning camera would')
    ap.add_argument('--mark-gap-us', type=int, metavar='US',
                    help="the marks' interval, instead of the rig's (to time when a mark restarts the counts)")
    ap.add_argument('--count-every', type=float, default=COUNT_EVERY_S, metavar='S',
                    help=f'seconds between counter reads (default {COUNT_EVERY_S})')
    ap.add_argument('--save', help='write the strobe times, frame PTS (no pictures), sensor counter reads, clock minima and inertial lines to this JSON file')
    args = ap.parse_args()
    # The bridge sets each sensor's frame time from the UVC rate, and it must be the trigger's.
    fps = str(round(1e6 / args.period_us))

    devices = {'L': args.left, 'R': args.right}
    for device in devices.values():
        control(device, '--set-fmt-video=width=1280,height=720,pixelformat=MJPG', '-p', fps)
        control(device, '-c', 'auto_exposure=1', '-c', 'backlight_compensation=2')
    on_exit([], devices.values())

    def bring_up(device):
        # Everything a camera needs to be in trigger mode, so one that comes back off the bus has it all.
        control(device, '--set-fmt-video=width=1280,height=720,pixelformat=MJPG', '-p', fps)
        control(device, '-c', 'auto_exposure=1', '-c', 'backlight_compensation=2')
        camera = Camera(device, buffers=16)
        camera.start()
        camera.control(CID_SHARPNESS, args.exposure_us)
        return camera

    cameras = {side: bring_up(device) for side, device in devices.items()}
    # The sensors themselves, read through the bridge (durbin.bridge) on handles of their own.
    sensors = {side: Sensor(device) for side, device in devices.items()}
    time.sleep(0.2)
    differ = mismatched(sensors['L'], sensors['R'])
    modes = {side: sensors[side].read(RESET_REGISTER) for side in sensors}
    frame_times = {side: (sensors[side].read(FRAME_LENGTH), sensors[side].read(LINE_LENGTH)) for side in sensors}

    port = next(iter(glob.glob('/dev/serial/by-id/usb-Espressif*')), None)
    if port is None:
        sys.exit('FAIL: no controller on USB')
    link = Link(lambda: serial.Serial(port, 115200, timeout=0))
    time.sleep(0.5)
    link.poll()
    link.write(IMU_RAW)          # volatile: the next IMUCFG or a reset undoes it
    imu_config = []
    feed = CaptureProcess(link, cameras, reopen={side: (lambda d=device: bring_up(d)) for side, device in devices.items()})
    lock_steps = [int(v) for v in args.lock.split()]

    # The rig (durbin.rig) is what a consumer runs; the offline check below records the same items
    # through a proxy of the feed and must agree with it. The devices are read by a process of their
    # own (durbin.feed): this loop may fall behind, the USB links may not.
    strobes, frames = {'L': [], 'R': []}, {'L': [], 'R': []}
    live_pairs, handed = [], {}
    hidden = {args.discard, args.hide_from_live} - {None}
    inertial, numbered, said = Inertial(), [], []
    # A camera back from the bus restarts its clock, so the offline check locks it again from the
    # first stream after its return; frames between the return and that stream are never placed.
    # Each segment is [first frame, end, the stream it starts in]; a stream is known by the strobe
    # index at its acknowledgement, so a lock looks only at its own stream's strobes: every stream
    # starts with the same anchors, which made a lock over all of them ambiguous.
    # A segment: [first frame, end frame or None, first strobe its lock may use].
    segments, camera_events, returning = {'L': [[0, None, 0]], 'R': [[0, None, 0]]}, [], {}
    stream_starts = {'L': [], 'R': []}
    acknowledged = False
    counting = True

    begin = time.monotonic()
    host_clock = ClockMap()
    reading = {'burst': 0}                   # counter reads left in the burst after a mark
    marks, backs = [], {'L': [], 'R': []}     # each mark's ending rise (controller); each return (host)

    def record(item):
        """Everything the feed delivers, for the offline check; True if the rig may see it too."""
        nonlocal acknowledged
        if item[0] == 'record':
            record = item[1]
            if record.kind == 'IMUCFG':
                imu_config.append(record.fields)
            # Lines from before this run are still in the pipe; count from our own acknowledgement.
            acknowledged = acknowledged or (record.kind == 'ACK' and record.fields[:1] == (str(REQUEST),))
            if acknowledged and counting:
                inertial.record(record)
                numbered.append(record)
                if record.kind in ('EVENT', 'ERROR', 'ACK'):
                    said.append((round(time.monotonic() - begin, 2), record.kind, *record.fields))
            if record.kind == 'ACK' and record.fields[:2] == (str(REQUEST), '0'):
                for side in stream_starts:
                    stream_starts[side].append(len(strobes[side]))
                for side in returning:
                    segments[side].append([len(frames[side]), None, stream_starts[side][-1]])
                returning.clear()
            if acknowledged and record.kind == 'EVENT' and record.fields[:2] == ('mark', str(REQUEST)):
                marks.append(float(record.fields[2]))
            if record.kind == 'EVENT' and record.fields[:1] == ('mark',):
                reading['burst'] = BURST_READS
                # The returning camera locks on the marked gap, from where it came back.
                for side, (first_frame, first_strobe) in returning.items():
                    segments[side].append([first_frame, None, first_strobe])
                returning.clear()
            edge = edge_of(record)
            if edge and acknowledged:      # a line left from an earlier run is read late
                host_clock.add(item[2], edge.time_us)
            if edge and edge.high and edge.channel in strobes:
                strobes[edge.channel].append(float(edge.time_us))
        elif item[0] == 'camera':
            camera_events.append(item[1:3])
            if item[2] == 'back':
                if segments[item[1]][-1][1] is None:
                    segments[item[1]][-1][1] = len(frames[item[1]])
                returning[item[1]] = (len(frames[item[1]]), len(strobes[item[1]]))
                backs[item[1]].append(time.monotonic() * 1e6)
                sensors[item[1]].close()
                sensors[item[1]] = Sensor(devices[item[1]])
        elif item[0] == 'frame':
            side = item[1]
            frames[side].append((item[2], item[3]))
            return not (side == 'L' and len(frames['L']) - 1 in hidden)
        return True

    class Recorded:
        """The feed as the rig sees it: every item recorded first, a hidden frame withheld."""
        stats = property(lambda self: feed.stats)
        taken = 0

        def take(self, timeout=0.01):
            items = feed.take(timeout=timeout)
            self.taken = len(items)
            return [item for item in items if record(item)]

        def command(self, *call):
            feed.command(*call)

    recorded = Recorded()
    rig = Rig(recorded, args.period_us, 3200, lock_steps)

    def handle(out):
        for got in out:
            if isinstance(got, Pair):
                live_pairs.append(round(got.time_us))      # not the pair: it holds both images
            elif isinstance(got, Sample):
                handed[got.kind] = handed.get(got.kind, 0) + 1

    def sensor_count():
        """Each sensor's frame counter, with the instant it was read and the stream it belongs to.

        The strobes this process has taken by then can lag the read by a second when it is busy
        (a camera relocking: findings.md), so the read is not compared with them. It is placed
        on the controller clock instead, and compared later with the strobes risen before it.
        """
        out = {}
        for side in sensors:
            try:
                value, start, end = sensors[side].read_timed(FRAME_COUNT)
            except OSError:          # the camera is off the bus: no count
                value = start = end = None
            out[side] = (value, start, end, len(stream_starts[side]) - 1)
        return out

    end = begin + args.seconds
    counts, dropped_at, marks_sent = [], None, 0
    next_count = begin + 2.0
    rig.start()
    try:
        while time.monotonic() < end:
            if time.monotonic() > next_count:
                counts.append(sensor_count())
                reading['burst'] = max(reading['burst'] - 1, 0)
                next_count = time.monotonic() + (BURST_EVERY_S if reading['burst'] else args.count_every)
            if args.drop_left is not None and dropped_at is None and time.monotonic() - begin > args.drop_left:
                dropped_at = time.monotonic() - begin
                left_usb = usb_device(devices['L'])
                try:
                    usb_authorize(left_usb, 0)
                    time.sleep(1.0)
                finally:
                    usb_authorize(left_usb, 1)
            if args.mark_every and time.monotonic() - begin > args.mark_every * (marks_sent + 1):
                marks_sent += 1
                # A mark restarts both counts (findings.md): read them just before it, so the
                # exposures no read can vouch for are only the few before the mark's long interval.
                counts.append(sensor_count())
                feed.command('write', f'MARK {REQUEST} {args.mark_gap_us}' if args.mark_gap_us else rig.mark_command)
            if args.starve and args.starve[0] < time.monotonic() - begin < args.starve[1]:
                spin = time.monotonic() + 0.065
                while time.monotonic() < spin:      # pure Python: holds the interpreter lock, as a busy consumer does
                    pass
            handle(rig.poll(timeout=0.002))
        counts.append(sensor_count())
        rig.stop()
        drain = time.monotonic() + 0.3
        while time.monotonic() < drain:
            handle(rig.poll(timeout=0.01))
        time.sleep(0.2)                    # the stream's DONE, after which IMUCFG is accepted
        counting = False                   # the restore restarts the sensor's reports
        feed.command('write', IMU_PLAIN)
        time.sleep(0.3)
        handle(rig.poll(timeout=0.01))
    finally:
        feed.close()
    handle(rig.poll(timeout=0.001))
    for camera in cameras.values():
        try:
            camera.close()      # the parent's copies; a camera that left the bus is already gone
        except OSError:
            pass

    if args.save:
        Path(args.save).write_text(json.dumps({'strobes': strobes, 'frames': frames, 'counts': counts,
                                               'stream_starts': stream_starts, 'marks': marks, 'clock': list(host_clock._low.values()),
                                               'inertial': [(r.kind, r.fields) for r in numbered if r.kind in ('IMU', 'IMURAW', 'IMUT')]}))
    if args.discard is not None and args.discard < len(frames['L']):
        del frames['L'][args.discard]
    failures, placed = [], {}
    print(f'{args.seconds:.0f} s at {args.period_us} us, exposure {args.exposure_us} us; '
          f'link drops {feed.stats["drops"]}, silences {feed.stats["silences"]}, restreams {feed.stats["restreams"]}, refused and asked again {feed.stats["refusals"]}, '
          f'frames dropped by a full feed {feed.dropped}, capture process real-time {feed.realtime}')
    print(f'  sensors: configured registers {"identical" if not differ else "DIFFER " + str({hex(r): v for r, v in differ.items()})}')
    if differ:
        failures.append(f'the two sensors are set differently: {sorted(hex(r) for r in differ)}')
    delays = {}                                   # each sensor's reads, then its delay's bounds
    for side in ('L', 'R'):
        if len(counts) < 2:
            failures.append('the run ended before the sensors were counted')
            break
        # The bridge restarts its sensor at every new stream (measured: any pause, even 50 ms),
        # from 0xFFFF, so a read counts the exposures of its own stream. Each read says the
        # sensor had counted e strobes of its stream: so some fixed delay d after a strobe, the
        # count steps, and d lies between (read start - strobe e) and (read end - strobe e - 1).
        # Every read of both sensors must admit one d. One exposure missed or added anywhere
        # moves its read's range by a whole period (8.3 ms) and leaves none.
        # The sensor restarts its count at any trigger off its frame time, a stream's anchors or
        # a mark alike (findings.md), so a read counts from its stream's first strobe
        # or from MARK_RECOUNT strobes before a mark's long interval, whichever it fits: the starts are hundreds of
        # strobes apart, so the choice cannot hide one missed exposure. A camera's own return
        # restarts it at no strobe: its reads until the next start are not counted.
        missing, returning_reads, ambiguous, delay = 0, 0, 0, [0, float('-inf'), float('inf')]
        delays[side] = delay
        back_at = [host_clock.controller_us(b) for b in backs[side]]
        for value, start, end, stream in (read[side] for read in counts):
            if value is None or stream < 0:
                missing += 1
                continue
            t0, t1 = host_clock.controller_us(start), host_clock.controller_us(end)
            first = stream_starts[side][stream]
            last = stream_starts[side][stream + 1] if stream + 1 < len(stream_starts[side]) else len(strobes[side])
            # The sensor resets the count inside the mark's long interval, once its frame time
            # runs out with no trigger: a read that ends after that moment may show the new count.
            gaps = [bisect.bisect_left(strobes[side], m, first, last) for m in marks if strobes[side][first] < m]
            starts = [first] + [g - MARK_RECOUNT for g in gaps
                                if 0 < g and strobes[side][g - 1] + args.period_us < t1]
            latest_back = max((b for b in back_at if b < t0), default=None)
            if latest_back is not None and strobes[side][starts[-1]] < latest_back:
                returning_reads += 1
                continue
            fits = []
            for begin_at in starts:
                low, high = count_delays(value, t0, t1, strobes[side][begin_at:last])
                if max(delay[1], low) < min(delay[2], high):
                    fits.append((low, high))
            if len(fits) > 1:
                ambiguous += 1
            low, high = fits[-1] if fits else count_delays(value, t0, t1, strobes[side][starts[-1]:last])
            delay[0], delay[1], delay[2] = delay[0] + 1, max(delay[1], low), min(delay[2], high)
        print(f'  {side}: {len(marks)} mark(s); {returning_reads} read(s) between a return and the next start, '
              f'{ambiguous} that fit more than one start')
        disagree = delay[0] and delay[1] >= delay[2]
        print(f'  {side}: sensor counter: {delay[0]} reads, {missing} with the camera off the bus; one delay from '
              f'strobe to count fits them all: {"none" if disagree else f"{delay[1]:.0f} to {delay[2]:.0f} us"}')
        if disagree:
            failures.append(f'{side}: no single delay from strobe to count explains every sensor read: an exposure was missed or added')
    if len(delays) == 2 and max(d[1] for d in delays.values()) >= min(d[2] for d in delays.values()):
        failures.append('the two sensors count their exposures at different delays from the strobe')
    for side, (lines, length) in frame_times.items():
        if not frame_time_matches(lines, length, args.period_us):
            failures.append(f'{side}: the sensor\'s frame time is {frame_time_us(lines, length):.0f} us, not the trigger\'s '
                            f'{args.period_us} us: its count restarts at every trigger off it')
    for side, value in modes.items():
        if not triggered(value):
            failures.append(f'{side}: the sensor is not waiting for its trigger (0x301A = {value:#06x})')
    print('  sensors: frame time ' + ', '.join(f'{s} {frame_time_us(*ft):.0f} us' for s, ft in frame_times.items())
          + f' against a trigger of {args.period_us} us')
    print(f'  sensors: 0x301A {", ".join(f"{s} {v:#06x}" for s, v in modes.items())}, '
          f'{"both in trigger mode" if all(map(triggered, modes.values())) else "NOT in trigger mode"}')
    for sensor in sensors.values():
        sensor.close()
    lost_lines = lost_messages(numbered)
    for name, c in sorted(inertial.channels.items()):
        print(f'  inertial {name}: {c.samples} samples, {c.rate_hz:.1f} Hz, skipped {c.breaks}, '
              f'backwards {c.backwards}{" " + str(c.steps_back) if c.steps_back else ""}, repeated {c.repeated}, '
              f'longest gap {c.longest_gap_us} us (the sensor\'s own schedule; a lost sample breaks the sequence)')
        if c.breaks or c.worst_back_us > IMU_CLOCK_BAR_US:
            failures.append(f'inertial {name}: {c.breaks} skipped, {c.backwards} backwards, '
                            f'worst step back {c.worst_back_us} us')
    print(f'  inertial raw reports, set and restored: {imu_config}')
    if [c[:1] for c in imu_config] != [('readback',), ('readback',)]:
        failures.append(f'inertial raw reports not both set and restored, read back: {imu_config}')
    for name in sorted(inertial.channels):
        fit = inertial.clocks.get(name) and inertial.clocks[name].fit()
        if not fit:
            failures.append(f'inertial {name}: no raw report to check its times against the sensor clock')
            continue
        raw = inertial.clocks[name]
        raw_period = raw.points[-1][0] / (len(raw.points) - 1)
        print(f'  inertial {name}: controller time against the sensor clock, rate {fit[0]:.6f}, '
              f'worst {fit[1]:.0f} us over {len(raw.points)} raw reports; on the sensor clock, '
              f'longest gap {raw.longest_gap_us()} us at {raw_period:.0f} us')
        if raw.longest_gap_us() > 3 * raw_period:
            failures.append(f'inertial {name}: the sensor itself went {raw.longest_gap_us()} us without a sample')
        if fit[1] > IMU_CLOCK_BAR_US:
            failures.append(f'inertial {name}: a time {fit[1]:.0f} us off the sensor clock, over the {IMU_CLOCK_BAR_US:.0f} us bar')
    if not inertial.channels:
        failures.append('no inertial sample during the run')
    print(f'  controller lines lost on the link: {lost_lines}')
    if lost_lines:
        failures.append(f'{lost_lines} controller lines lost on the link')
    if feed.stats['restreams']:
        failures.append(f'the controller ended the stream {feed.stats["restreams"]} time(s): the host stopped reading it')
    for side in ('L', 'R'):
        seqs = [s for s, _ in frames[side]]
        skipped = sum(b - a - 1 for a, b in zip(seqs, seqs[1:]) if b - a > 1)
        spans = [(lo, len(frames[side]) if hi is None else hi) for lo, hi, _ in segments[side]]
        between = len(frames[side]) - sum(hi - lo for lo, hi in spans)
        result, lost, stale_total, locked_all = [], 0, 0, True
        for n, (lo, hi) in enumerate(spans):
            pts = [p / PTS_TICKS_PER_US for p in unwrap32([p for _, p in frames[side][lo:hi]])]
            clock = FrameClock()
            first = segments[side][n][2]
            stale = clock.lock_skipping(pts, strobes[side][first:first + LOCK_WINDOW], LOCK_FRAMES)
            if stale is None:
                failures.append(f'{side}: no unique lock of the first {LOCK_FRAMES} frames of segment {n} to the strobes')
                locked_all = False
                continue
            stale_total += stale
            result += [clock.place(p, strobes[side]) for p in pts[stale:]]
            lost += clock.lost
        if not locked_all:
            placed[side] = []
            continue
        if stale_total:
            print(f'  {side}: {stale_total} frame(s) before a lock skipped: a stopped stream\'s stranded exposure')
        good = [r for r in result if r]
        worst = max((abs(r.residual_us) for r in good), default=float('nan'))
        named = sorted(set(range(good[0].strobe, good[-1].strobe + 1)) - {r.strobe for r in good}) if good else []
        print(f'  {side}: strobes {len(strobes[side])}, frames {len(result)} (driver sequence gaps {skipped}), '
              f'placed {len(good)}, refused {len(result) - len(good)}, lost {len(named)}'
              f'{" at strobes " + str(named[:10]) if named else ""}, worst residual {worst:.2f} us, '
              f'frames without metadata {feed.unpaired[side]}, locked {len(spans)} time(s)'
              f'{f", {between} frames between a return and its lock not placed" if between else ""}')
        if len(good) != len(result):
            failures.append(f'{side}: {len(result) - len(good)} frames landed on no strobe')
        if worst > RESIDUAL_BAR_US:
            failures.append(f'{side}: worst residual {worst:.2f} us over the {RESIDUAL_BAR_US} us bar')
        placed[side] = result
    pairs = pair(placed['L'], placed['R'])
    apart = [abs(r.time_us - lf.time_us) for lf, r in pairs]
    wrong = sum(d > RESIDUAL_BAR_US for d in apart)
    print(f'  stereo: {len(pairs)} pairs, strobes apart at most {max(apart, default=float("nan")):.1f} us, '
          f'pairs of different exposures {wrong}')
    if wrong:
        failures.append(f'{wrong} pairs joined different exposures')
    offline = [round(lf.time_us) for lf, _ in pairs]
    online = live_pairs
    relocks = rig.relocks
    print(f'  live: {len(online)} pairs, lost {rig.sync.lost}, unpaired {rig.sync.unpaired}, '
          f'streams asked again for a lock {relocks}; the same exposures as offline: {online == offline[:len(online)]}; '
          f'inertial samples handed over {handed}')
    if args.hide_from_live is not None:
        if relocks != 1 or len(online) < len(offline) - 2 * 120:
            failures.append(f'the live pairer did not recover from a hidden frame: {relocks} re-asks, {len(online)} pairs')
    elif online != offline[:len(online)] or len(offline) - len(online) > 4:
        failures.append(f'the live pairer gave {len(online)} pairs, the offline check {len(offline)}, and they differ')
    print(f'  controller said: {said[:12]}{" ..." if len(said) > 12 else ""}')
    if camera_events:
        print(f'  cameras: {camera_events}')
    if args.drop_left is not None and camera_events != [('L', 'lost'), ('L', 'back')]:
        failures.append(f'the left camera was taken off the bus and came back as {camera_events}')
    elif args.drop_left is None and camera_events:
        failures.append(f'a camera left the bus: {camera_events}')
    if not pairs:
        failures.append('no stereo pair')
    for failure in failures:
        print('FAIL:', failure)
    print('ok' if not failures else f'{len(failures)} check(s) failed')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
