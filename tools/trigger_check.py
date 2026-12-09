#!/usr/bin/env python3
"""Run the hardware trigger and say what the cameras did.

Needs the controller on a serial port and both cameras on V4L2. It is the only
thing that may own them while it runs. Exits 1 when a check fails.

    tools/trigger_check.py --left /dev/video2 --right /dev/video0 --period-us 8328
"""
import argparse
import glob
import statistics
import subprocess
import sys
import time

import serial

sys.path.insert(0, __file__.rsplit('/', 2)[0])
from durbin.cleanup import on_exit  # noqa: E402
from durbin.protocol import edge_of, lost_messages, parse_line  # noqa: E402
from durbin.timing import (exposures, min_slaved_period_us, stereo_skew,  # noqa: E402
                           trigger_rises, trigger_to_exposure)

REQUEST = 11


def control(device, *settings):
    subprocess.run(['v4l2-ctl', '-d', device, *settings], capture_output=True, check=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--port', default='')
    ap.add_argument('--left', required=True)
    ap.add_argument('--right', required=True)
    ap.add_argument('--period-us', type=int, default=33333)
    ap.add_argument('--seconds', type=float, default=5.0)
    ap.add_argument('--exposure-us', type=int, default=600)
    ap.add_argument('--size', default='1280x720')
    args = ap.parse_args()
    port = args.port or next(iter(glob.glob('/dev/serial/by-id/usb-Espressif*')), '')
    if not port:
        sys.exit('ERROR: no controller serial port found; pass --port')
    width, height = args.size.split('x')
    cameras = {'L': args.left, 'R': args.right}
    for device in cameras.values():
        control(device, f'--set-fmt-video=width={width},height={height},pixelformat=MJPG', '-p', '120')
        # Trigger mode 2 is the hardware pulse; exposure must be manual in it.
        control(device, '-c', 'auto_exposure=1')
        control(device, '-c', 'backlight_compensation=2')
    streams = {side: subprocess.Popen(['v4l2-ctl', '-d', device, '--stream-mmap', '--stream-count=1000000'],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
               for side, device in cameras.items()}
    on_exit(streams.values(), cameras.values())
    time.sleep(1.0)
    for device in cameras.values():
        # The exact exposure word only takes effect on a running stream.
        control(device, '-c', f'sharpness={args.exposure_us}')
    link = serial.Serial(port, 115200, timeout=0.05)
    link.write(b'\n')
    time.sleep(0.1)
    link.reset_input_buffer()
    link.write(f'STREAM {REQUEST} {args.period_us} 3200\n'.encode())
    data, start, kept = b'', time.monotonic(), time.monotonic()
    while time.monotonic() - start < args.seconds:
        data += link.read(8192)
        if time.monotonic() - kept > 0.25:
            link.write(f'KEEP {REQUEST}\n'.encode())
            kept = time.monotonic()
    link.write(f'STOP {REQUEST}\n'.encode())
    stop = time.monotonic()
    while time.monotonic() - stop < 1.0:
        data += link.read(8192)
    link.close()
    frames = {}
    for side, stream in streams.items():
        stream.terminate()
        frames[side] = stream.stderr.read().count(b'<')
    for device in cameras.values():
        control(device, '-c', 'backlight_compensation=0')

    records = [r for r in map(parse_line, data.split(b'\n')) if r]
    acked = any(r.kind == 'ACK' and r.fields[:1] == (str(REQUEST),) for r in records)
    first = next((i for i, r in enumerate(records) if r.kind == 'ACK'), 0)
    edges = [e for e in map(edge_of, records[first:]) if e]
    triggers = trigger_rises(edges)
    shots = {side: exposures(edges, side) for side in cameras}
    print(f'period {args.period_us} us, exposure asked {args.exposure_us} us, {args.seconds:.0f} s')
    if args.period_us < min_slaved_period_us(args.exposure_us):
        print(f'  WARNING: below {min_slaved_period_us(args.exposure_us)} us the cameras do not start '
              'an exposure on every pulse at this exposure (docs/findings.md, Trigger regimes)')
    # Counted from the acknowledgement on: lines sent while nobody was reading are not this run's.
    lost = lost_messages(records[first:])
    print(f'  triggers {len(triggers)}   controller messages lost {lost}')
    failures = []
    if lost:
        failures.append(f'{lost} controller messages lost')
    if not acked:
        failures.append('the controller did not accept STREAM')
    for side in cameras:
        widths = [s.width_us for s in shots[side]]
        delays = [d for d in trigger_to_exposure(triggers, shots[side]) if d is not None]
        if not widths or not delays:
            failures.append(f'{side}: no exposures')
            print(f'  {side}: exposures 0   usb frames {frames[side]}')
            continue
        print(f'  {side}: exposures {len(widths)}   usb frames {frames[side]}   '
              f'width {statistics.median(widths):.0f} us ({min(widths)}..{max(widths)})   '
              f'trigger to exposure {statistics.median(delays):.0f} us ({min(delays)}..{max(delays)})')
        if len(delays) != len(triggers):
            failures.append(f'{side}: {len(triggers) - len(delays)} triggers gave no exposure')
        if abs(statistics.median(widths) - args.exposure_us) > max(10, 0.02 * args.exposure_us):
            failures.append(f'{side}: exposure {statistics.median(widths):.0f} us, asked {args.exposure_us}')
        if frames[side] < len(triggers) - 2:
            failures.append(f'{side}: {len(triggers) - frames[side]} frames short of the triggers')
    skews = stereo_skew(shots['L'], shots['R'])
    if skews:
        print(f'  right minus left exposure start: median {statistics.median(skews):.1f} us '
              f'({min(skews)}..{max(skews)}), {len(skews)} pairs')
        if max(map(abs, skews)) > 50:
            failures.append(f'stereo skew reached {max(map(abs, skews))} us')
    else:
        failures.append('no stereo pairs')
    for failure in failures:
        print(f'FAIL {failure}')
    print('ok' if not failures else f'{len(failures)} check(s) failed')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
