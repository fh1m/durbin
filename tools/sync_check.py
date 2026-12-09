#!/usr/bin/env python3
"""Check that every frame of both cameras is named by its own exposure, live.

Puts both cameras in trigger mode, captures video and metadata straight from
V4L2 (`durbin.capture`), records the controller's strobe edges through
`durbin.link`, then locks each camera's clock to its strobes and places every
frame (`durbin.sync`). Fails if a lock is not unique, if any frame lands on no
strobe, if a placed frame's residual exceeds 5 us, or if a left and a right
frame are paired from different exposures. Lost frames are named by their
strobe, not failed: a lost frame that is named is the point.

No picture is kept or written anywhere.
"""
import argparse
import glob
import subprocess
import sys
import time
from pathlib import Path

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from durbin.capture import PTS_TICKS_PER_US, Camera  # noqa: E402
from durbin.cleanup import on_exit  # noqa: E402
from durbin.link import Link  # noqa: E402
from durbin.protocol import edge_of  # noqa: E402
from durbin.sync import FrameClock, pair, unwrap32  # noqa: E402

REQUEST = 61
CID_SHARPNESS = 0x0098091B       # the exact exposure word, in microseconds (findings.md)
RESIDUAL_BAR_US = 5.0
LOCK_FRAMES = 60


def control(device, *settings):
    subprocess.run(['v4l2-ctl', '-d', device, *settings], check=False, capture_output=True)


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
    args = ap.parse_args()

    devices = {'L': args.left, 'R': args.right}
    for device in devices.values():
        control(device, '--set-fmt-video=width=1280,height=720,pixelformat=MJPG', '-p', '120')
        control(device, '-c', 'auto_exposure=1', '-c', 'backlight_compensation=2')
    on_exit([], devices.values())
    cameras = {side: Camera(device) for side, device in devices.items()}
    for camera in cameras.values():
        camera.start()
    for camera in cameras.values():
        camera.control(CID_SHARPNESS, args.exposure_us)

    port = next(iter(glob.glob('/dev/serial/by-id/usb-Espressif*')), None)
    if port is None:
        sys.exit('FAIL: no controller on USB')
    link = Link(lambda: serial.Serial(port, 115200, timeout=0))
    time.sleep(0.5)
    link.poll()
    link.stream(REQUEST, args.period_us, 3200, *[int(v) for v in args.lock.split()])

    strobes, frames = {'L': [], 'R': []}, {'L': [], 'R': []}
    end = time.monotonic() + args.seconds
    while time.monotonic() < end:
        for record in link.poll():
            edge = edge_of(record)
            if edge and edge.high and edge.channel in strobes:
                strobes[edge.channel].append(float(edge.time_us))
        for side, camera in cameras.items():
            for sequence, pts, _ in camera.read(timeout=0.002):
                frames[side].append((sequence, pts))
    link.stop()
    for _ in range(20):
        link.poll()
        for camera in cameras.values():
            camera.read(timeout=0.01)
    for camera in cameras.values():
        camera.close()

    if args.discard is not None and args.discard < len(frames['L']):
        del frames['L'][args.discard]
    failures, placed = [], {}
    print(f'{args.seconds:.0f} s at {args.period_us} us, exposure {args.exposure_us} us; '
          f'link drops {link.drops}, silences {link.silences}, restreams {link.restreams}')
    for side in ('L', 'R'):
        seqs = [s for s, _ in frames[side]]
        skipped = sum(b - a - 1 for a, b in zip(seqs, seqs[1:]) if b - a > 1)
        pts = [p / PTS_TICKS_PER_US for p in unwrap32([p for _, p in frames[side]])]
        clock = FrameClock()
        if not clock.lock(pts[:LOCK_FRAMES], strobes[side]):
            failures.append(f'{side}: no unique lock of the first {LOCK_FRAMES} frames to the strobes')
            placed[side] = []
            continue
        result = [clock.place(p, strobes[side]) for p in pts]
        good = [r for r in result if r]
        worst = max((abs(r.residual_us) for r in good), default=float('nan'))
        named = sorted(set(range(good[0].strobe, good[-1].strobe + 1)) - {r.strobe for r in good}) if good else []
        print(f'  {side}: strobes {len(strobes[side])}, frames {len(pts)} (driver sequence gaps {skipped}), '
              f'placed {len(good)}, refused {len(pts) - len(good)}, lost {clock.lost}'
              f'{" at strobes " + str(named[:10]) if named else ""}, worst residual {worst:.2f} us, '
              f'frames without metadata {cameras[side].pairer.unpaired}')
        if len(good) != len(pts):
            failures.append(f'{side}: {len(pts) - len(good)} frames landed on no strobe')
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
    if not pairs:
        failures.append('no stereo pair')
    for failure in failures:
        print('FAIL:', failure)
    print('ok' if not failures else f'{len(failures)} check(s) failed')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
