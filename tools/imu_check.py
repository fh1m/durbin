#!/usr/bin/env python3
"""Does the inertial unit start every time, and keep its rate?

Resets the controller N times through its USB serial bridge and counts the
inertial records in the seconds after each start. Fails if any start is silent
or any rate is outside the tolerance.
"""
import argparse
import glob
import statistics
import sys
import time
from pathlib import Path

import serial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from durbin.protocol import lost_messages, parse_line  # noqa: E402

KINDS = ("ACCEL", "GYRO")


def listen(port, seconds):
    end, data = time.monotonic() + seconds, b""
    while time.monotonic() < end:
        data += port.read(8192)
    return [r for r in map(parse_line, data.split(b"\n")) if r]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", default=None)
    ap.add_argument("--starts", type=int, default=10)
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--min-hz", type=float, default=150.0)
    args = ap.parse_args()
    path = args.port or glob.glob("/dev/serial/by-id/usb-Espressif*")[0]
    bad = 0
    for start in range(args.starts):
        with serial.Serial(path, 115200, timeout=0.05) as port:
            port.dtr = False
            port.rts = True
            time.sleep(0.1)
            port.rts = False
            # Read through the start: a controller nobody reads drops its own lines.
            boot = listen(port, 2.5)
            records = listen(port, args.seconds)
        records = [r for r in records if r.boot == records[-1].boot] if records else []
        rates = {k: sum(r.kind == "IMU" and r.fields[0] == k for r in records) / args.seconds for k in KINDS}
        first = next((int(r.fields[1]) for r in boot + records if r.kind == "IMU" and r.boot == records[-1].boot), None)
        lost = lost_messages(records)
        ok = min(rates.values()) >= args.min_hz and lost == 0
        bad += not ok
        print(f"start {start}: first sample at {first} us  " +
              "  ".join(f"{k} {rates[k]:.0f} Hz" for k in KINDS) +
              f"  lost {lost}  {'ok' if ok else 'FAIL'}")
    print("ok" if not bad else f"FAIL: {bad} of {args.starts} starts")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
