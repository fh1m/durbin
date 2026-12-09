#!/usr/bin/env python3
"""Stream the trigger for a long time through `durbin.link` and count what broke.

Reports USB drops, reconnects and controller restarts, and every gap in the
trigger longer than three periods, so a link drop shows as the time the cameras
were dark. Cameras are not needed.

    python3 tools/stream_soak.py --seconds 600 --period-us 11111
"""
import argparse
import glob
import sys
import time
from pathlib import Path

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from durbin.link import Link  # noqa: E402
from durbin.protocol import edge_of  # noqa: E402

REQUEST = 41


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--seconds', type=float, default=600.0)
    ap.add_argument('--period-us', type=int, default=11111)
    ap.add_argument('--lock', default='', help='"4 10" for the 120 Hz lock')
    args = ap.parse_args()

    def open_port():
        paths = glob.glob('/dev/serial/by-id/usb-Espressif*')
        if not paths:
            raise OSError('no controller on USB')
        return serial.Serial(paths[0], 115200, timeout=0.05)

    link = Link(open_port)
    lock = [int(v) for v in args.lock.split()]
    link.stream(REQUEST, args.period_us, 3200, *lock)
    start, rises, gaps, last = time.monotonic(), 0, [], None
    while time.monotonic() - start < args.seconds:
        for record in link.poll():
            edge = edge_of(record)
            if edge and edge.channel == 'T' and edge.high:
                rises += 1
                if last is not None and record.boot == last[0] and \
                        edge.time_us - last[1] > 3 * args.period_us:
                    gaps.append((round(time.monotonic() - start, 1), (edge.time_us - last[1]) / 1e3))
                last = (record.boot, edge.time_us)
    link.stop()
    for _ in range(10):
        link.poll()
        time.sleep(0.05)
    expected = args.seconds * 1e6 / args.period_us
    print(f'{args.seconds:.0f} s at {args.period_us} us: trigger rises seen {rises} of about {expected:.0f}')
    print(f'  USB drops {link.drops}, reconnects {link.reconnects}, controller restarts {link.restarts}')
    print(f'  trigger gaps over three periods: {len(gaps)}' + ''.join(f'\n    at {t} s, {ms:.1f} ms dark' for t, ms in gaps[:20]))


if __name__ == '__main__':
    main()
