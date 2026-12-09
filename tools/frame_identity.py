#!/usr/bin/env python3
"""Prove which picture belongs to which exposure, from the pictures.

Runs the trigger at 30 Hz and steps the exposure between two values about once
a second. Each picture is matched to the exposure nearest it in time, and the
match is checked against the picture: its brightness must
be that exposure's, as the strobe pin measured it. Fails if any picture shows
another exposure, if an exposure has no picture or two, or if the scene is too
dark for the two exposures to differ.

Needs OpenCV on the host; no picture is written anywhere.
"""
import argparse
import itertools
import fcntl
import glob
import os
import statistics
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from durbin.cleanup import on_exit  # noqa: E402
from durbin.identity import disagreements, nearest_in_time, steps, two_levels  # noqa: E402
from durbin.protocol import edge_of, lost_messages, parse_line  # noqa: E402
from durbin.timing import exposures, trigger_rises  # noqa: E402

REQUEST = 21


VIDIOC_S_CTRL, CID_SHARPNESS = 0xC008561C, 0x0098091B


def write_exposure(handles, microseconds):
    """Write the exact exposure word to every camera; return host times just before and just after."""
    before = time.monotonic_ns()
    for handle in handles:
        fcntl.ioctl(handle, VIDIOC_S_CTRL, struct.pack('Ii', CID_SHARPNESS, microseconds))
    return before, time.monotonic_ns()


def control(device, *settings):
    subprocess.run(['v4l2-ctl', '-d', device, *settings], check=False, capture_output=True)


class Reader(threading.Thread):
    def __init__(self, device, width, height):
        super().__init__(daemon=True)
        self.cap = cv2.VideoCapture(os.path.realpath(device), cv2.CAP_V4L2)
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        # The camera's 120 fps mode is the only one in which the exposure word and the
        # strobe pin are exact (findings.md); OpenCV otherwise leaves it at 30.
        self.cap.set(cv2.CAP_PROP_FPS, 120)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 4)
        # The compressed picture as the camera sent it: a full decode takes longer
        # than a 120 Hz frame on the vehicle computer and half the pictures are lost.
        self.cap.set(cv2.CAP_PROP_CONVERT_RGB, 0)
        self.frames, self.stop = [], False

    def run(self):
        while not self.stop:
            if not self.cap.grab():
                continue
            arrived = time.monotonic_ns()
            # The kernel's stamp for this picture (monotonic clock), which does not
            # carry this thread's scheduling; the read time when the driver gives none.
            stamp = int(self.cap.get(cv2.CAP_PROP_POS_MSEC) * 1e6)
            ok, packed = self.cap.retrieve()
            if not ok:
                continue
            small = cv2.imdecode(packed.reshape(-1), cv2.IMREAD_REDUCED_GRAYSCALE_8)
            if small is not None:
                self.frames.append((stamp if 0 < arrived - stamp < 1e9 else arrived, float(small.mean())))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--port', default='')
    ap.add_argument('--left', required=True)
    ap.add_argument('--right', required=True)
    ap.add_argument('--seconds', type=float, default=8.0)
    ap.add_argument('--period-us', type=int, default=33333)
    ap.add_argument('--lock', default='', help='the two fractional steps of the delay lock, as "4 10", for 8328 us')
    ap.add_argument('--low-us', type=int, default=400)
    ap.add_argument('--high-us', type=int, default=2400)
    args = ap.parse_args()
    port = args.port or next(iter(glob.glob('/dev/serial/by-id/usb-Espressif*')), '')
    cameras = {'L': args.left, 'R': args.right}
    for device in cameras.values():
        control(device, '--set-fmt-video=width=1280,height=720,pixelformat=MJPG', '-p', '120')
        control(device, '-c', 'auto_exposure=1')
        control(device, '-c', 'backlight_compensation=2')
    readers = {side: Reader(device, 1280, 720) for side, device in cameras.items()}
    for device in cameras.values():
        control(device, '-c', 'backlight_compensation=2')
    for device in cameras.values():
        rate = subprocess.run(['v4l2-ctl', '-d', device, '-P'], capture_output=True, text=True).stdout
        if '120.000' not in rate:
            sys.exit(f'FAIL: {device} is not in its 120 fps mode: {" ".join(rate.split())}')
    on_exit([], cameras.values())
    for reader in readers.values():
        reader.start()
    time.sleep(1.0)

    link = serial.Serial(port, 115200, timeout=0.02)
    link.write(b'\n')
    time.sleep(0.2)
    link.reset_input_buffer()
    data, probes = b'', []
    for n in range(1, 13):
        sent = time.monotonic_ns()
        link.write(b'CLOCK %d\n' % n)
        end = time.monotonic() + 0.05
        while time.monotonic() < end:
            chunk = link.read(4096)
            got = time.monotonic_ns()
            for line in chunk.split(b'\n'):
                record = parse_line(line)
                if record and record.kind == 'CLOCK' and record.fields[0] == str(n):
                    probes.append((got - sent, (sent + got) // 2 - int(record.fields[1]) * 1000))
                    end = 0
    host_minus_device_ns = min(probes)[1] if probes else None

    link.write(f'STREAM {REQUEST} {args.period_us} 3200 {args.lock}'.strip().encode() + b'\n')
    handles = [open(os.path.realpath(device), 'rb+', buffering=0) for device in cameras.values()]
    writes = []
    start = kept = stepped = time.monotonic()
    level = args.low_us
    while time.monotonic() - start < args.seconds:
        data += link.read(8192)
        now = time.monotonic()
        if now - kept > 0.25:
            link.write(f'KEEP {REQUEST}\n'.encode())
            kept = now
        if now - stepped > 1.0 or stepped == start:
            # The exact exposure word only takes effect on a running stream.
            writes.append(write_exposure(handles, level))
            level = args.high_us if level == args.low_us else args.low_us
            stepped = time.monotonic()
    link.write(f'STOP {REQUEST}\n'.encode())
    end = time.monotonic() + 1.5
    while time.monotonic() < end:
        data += link.read(8192)
    link.close()
    for reader in readers.values():
        reader.stop = True
    time.sleep(0.3)
    for device in cameras.values():
        control(device, '-c', 'backlight_compensation=0')

    records = [r for r in map(parse_line, data.split(b'\n')) if r]
    first = next((i for i, r in enumerate(records) if r.kind == 'ACK'), None)
    failures = []
    if first is None:
        sys.exit('FAIL: the controller did not accept STREAM')
    edges = [e for e in map(edge_of, records[first:]) if e]
    triggers = trigger_rises(edges)
    lost = lost_messages(records[first:])
    print(f'triggers {len(triggers)}, controller messages lost {lost}')
    if lost:
        failures.append('controller messages lost')
    if host_minus_device_ns is None:
        sys.exit('FAIL: the controller did not answer CLOCK')
    for side, reader in readers.items():
        shots = exposures(edges, side)
        widths = [s.width_us for s in shots]
        starts = [s.start_us * 1000 + host_minus_device_ns for s in shots]
        # A picture that arrives after the stream stopped is the camera free-running again.
        frames = [f for f in reader.frames if shots and f[0] < starts[-1] + args.period_us * 1000]
        brightness = [b for _, b in frames]
        print(f'  {side}: exposures {len(shots)}  pictures {len(frames)}  '
              f'exposure levels {min(widths, default=0)}..{max(widths, default=0)} us  '
              f'brightness {min(brightness, default=0):.1f}..{max(brightness, default=0):.1f}')
        if not shots or not two_levels(widths, 1.3) or not two_levels(brightness, 1.3):
            failures.append(f'{side}: the two exposures do not show as two levels on the strobe and in brightness')
            for name, series, grain in (('widths', widths, 500), ('brightness', brightness, 10)):
                runs = [[k, len(list(g))] for k, g in itertools.groupby(round(v / grain) * grain for v in series)]
                print(f'     {name}, value x count: ' + ' '.join(f'{k:g}x{n}' for k, n in runs[:40]))
            continue
        matched = nearest_in_time(starts, [arrived for arrived, _ in frames], args.period_us * 1000)
        own = disagreements(widths, brightness, matched)
        before = disagreements(widths, brightness, matched, back=1)
        first = matched[0]
        missing = sorted(set(range(first, len(shots))) - set(matched))
        doubled = len(matched) - len(set(matched))
        delays = [(arrived - starts[m]) / 1e6 for (arrived, _), m in zip(frames, matched) if m >= 0]
        print(f'     matched to the exposure nearest in time; first picture is exposure {first}')
        print(f'     pictures whose brightness is not that exposure\'s: {own}   not the one before it: {before}')
        print(f'     exposures after the first with no picture: {len(missing)}   with two: {doubled}')
        print(f'     arrival minus exposure start, by the USB clock mapping (itself good to a few ms): '
              f'{statistics.median(delays):.1f} ms ({min(delays):.1f}..{max(delays):.1f})')
        # Independent of the clock mapping: a changed picture that arrives sooner after the
        # write than one trigger period cannot be from an exposure before the write.
        changed = steps(brightness)
        soonest = min(((frames[j][0] - wrote) / 1e6 for wrote, _ in writes[1:]
                       for j in changed if frames[j][0] > wrote
                       and not any(wrote < frames[k][0] < frames[j][0] for k in changed)), default=None)
        print(f'     soonest changed picture after an exposure write began: {soonest:.1f} ms '
              f'(trigger period {args.period_us / 1000:.1f} ms)' if soonest is not None else '     no step seen')
        if own:
            failures.append(f'{side}: {own} pictures do not show the exposure they are matched to')
        if not before:
            failures.append(f'{side}: the run cannot tell an exposure from the one before it')
        if missing or doubled:
            failures.append(f'{side}: {len(missing)} exposures without a picture, {doubled} with two')
        if soonest is None or soonest >= args.period_us / 1000:
            failures.append(f'{side}: no changed picture arrived within one period of its write')
    for failure in failures:
        print('FAIL:', failure)
    print('ok' if not failures else f'{len(failures)} check(s) failed')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
