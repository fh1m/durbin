#!/usr/bin/env python3
"""Which trigger periods does every camera follow?

For each period, sends one train of pulses and counts the exposures on each
strobe pin and the frames each camera delivered. A period is good when every
pulse gave one exposure and one frame on both cameras.
"""
import argparse
import fcntl
import glob
import os
import subprocess
import sys
import time
from pathlib import Path

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from durbin.cleanup import on_exit  # noqa: E402
from durbin.protocol import edge_of, lost_messages, parse_line  # noqa: E402
from durbin.timing import exposures, trigger_rises  # noqa: E402


def control(device, *settings):
    subprocess.run(['v4l2-ctl', '-d', device, *settings], check=False, capture_output=True)


def drain(stream):
    try:
        return (os.read(stream.stderr.fileno(), 1 << 20) or b'').count(b'<')
    except BlockingIOError:
        return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--port', default='')
    ap.add_argument('--left', required=True)
    ap.add_argument('--right', required=True)
    ap.add_argument('--periods', default='8200,8250,8300,8328,8340,8400,8500,8700,9000,9500,10000,10050,'
                    '10500,11111,12000,14000,16667,20000,25000,33333')
    ap.add_argument('--exposure-us', type=int, default=600)
    ap.add_argument('--high-us', type=int, default=3200)
    ap.add_argument('--repeats', type=int, default=2)
    args = ap.parse_args()
    port = args.port or next(iter(glob.glob('/dev/serial/by-id/usb-Espressif*')), '')
    cameras = {'L': args.left, 'R': args.right}
    for device in cameras.values():
        control(device, '--set-fmt-video=width=1280,height=720,pixelformat=MJPG', '-p', '120')
        control(device, '-c', 'auto_exposure=1')
        control(device, '-c', 'backlight_compensation=2')
    streams = {side: subprocess.Popen(['v4l2-ctl', '-d', device, '--stream-mmap', '--stream-count=1000000'],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
               for side, device in cameras.items()}
    on_exit(streams.values(), cameras.values())
    for stream in streams.values():
        fcntl.fcntl(stream.stderr, fcntl.F_SETFL, os.O_NONBLOCK)
    time.sleep(1.0)
    for device in cameras.values():
        control(device, '-c', f'sharpness={args.exposure_us}')
    link = serial.Serial(port, 115200, timeout=0.02)
    link.write(b'\n')
    time.sleep(0.2)
    link.reset_input_buffer()

    def burst(request, count, period):
        for stream in streams.values():
            drain(stream)
        link.write(f'PULSE {request} {count} {period} {args.high_us}\n'.encode())
        data, end = b'', time.monotonic() + count * period / 1e6 + 0.6
        while time.monotonic() < end:
            data += link.read(8192)
        records = [r for r in map(parse_line, data.split(b'\n')) if r]
        first = next((i for i, r in enumerate(records) if r.kind == 'ACK' and r.fields[:1] == (str(request),)), None)
        if first is None:
            return None
        edges = [e for e in map(edge_of, records[first:]) if e]
        return (len(trigger_rises(edges)), {side: len(exposures(edges, side)) for side in cameras},
                {side: drain(stream) for side, stream in streams.items()}, lost_messages(records[first:]))

    # One slow train first, so the cameras are past whatever they do at stream start.
    burst(1, 20, 33333)
    print('period_us  rate_hz  pulses  exposures L/R  frames L/R  lost  verdict')
    request, bad = 1, []
    for period in [int(p) for p in args.periods.split(',')]:
        count = min(120, 1_500_000 // period)
        for _ in range(args.repeats):
            request += 1
            result = burst(request, count, period)
            if result is None:
                print(f'{period:9d}  refused by the controller')
                continue
            pulses, shots, frames, lost = result
            good = pulses == count and all(shots[s] == count and frames[s] == count for s in cameras) and not lost
            if not good:
                bad.append(period)
            print(f'{period:9d}  {1e6 / period:7.2f}  {pulses:6d}  {shots["L"]:5d}/{shots["R"]:<5d}  '
                  f'{frames["L"]:5d}/{frames["R"]:<5d}  {lost:4d}  {"ok" if good else "NOT FOLLOWED"}')
    link.close()
    for stream in streams.values():
        stream.terminate()
    for device in cameras.values():
        control(device, '-c', 'backlight_compensation=0')
    print('periods not followed:', sorted(set(bad)) or 'none')
    return 0


if __name__ == '__main__':
    sys.exit(main())
