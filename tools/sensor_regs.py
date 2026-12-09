#!/usr/bin/env python3
"""Read, or set, a DECXIN camera's AR0234 registers through its bridge (durbin.bridge).

    sensor_regs.py /dev/mongla_cam_forward 0x3000 0x301a      # read registers
    sensor_regs.py /dev/mongla_cam_forward --dump 0x3000 0x3200 > left.json
    sensor_regs.py /dev/mongla_cam_forward --write 0x3070=2    # colour bars until the next stream start

The sensor answers only while its camera streams, so this starts a stream of its own
when the camera is free and reads beside the running one when it is not. A write is
volatile and is read back; the OTP registers are refused.
"""
import argparse
import errno
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from durbin.bridge import Sensor  # noqa: E402
from durbin.capture import Camera  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('device')
    ap.add_argument('registers', nargs='*', type=lambda v: int(v, 0))
    ap.add_argument('--dump', nargs=2, type=lambda v: int(v, 0), metavar=('LO', 'HI'),
                    help='every even register in [LO, HI), as JSON')
    ap.add_argument('--write', action='append', default=[], metavar='REG=VALUE')
    args = ap.parse_args()

    try:
        camera = Camera(args.device)
        camera.start()
    except OSError as e:
        if e.errno != errno.EBUSY:
            raise
        camera = None                    # someone else streams it; the sensor is awake
    sensor = Sensor(args.device)
    try:
        if sensor.read(0x3000) == 0xFFFF:
            sys.exit('FAIL: the sensor does not answer (chip version 0xFFFF)')
        failed = 0
        for item in args.write:
            register, value = (int(v, 0) for v in item.split('='))
            sensor.write(register, value)
            back = sensor.read(register)
            print(f'{register:#06x} <- {value:#06x}: reads {back:#06x}', 'ok' if back == value else 'FAIL')
            failed += back != value
        for register in args.registers:
            value = sensor.read(register)
            print(f'{register:#06x} = {value:#06x} ({value})')
        if args.dump:
            json.dump({f'{r:#06x}': sensor.read(r) for r in range(args.dump[0], args.dump[1], 2)}, sys.stdout, indent=0)
            print()
        return 1 if failed else 0
    finally:
        sensor.close()
        if camera:
            camera.close()


if __name__ == '__main__':
    sys.exit(main())
