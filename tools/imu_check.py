#!/usr/bin/env python3
"""Does the inertial unit start every time, and keep its rate?

Resets the controller N times through its USB serial bridge and counts the
inertial records in the seconds after each start. Fails if any start is silent
or any rate is outside the tolerance.
"""
import argparse
import glob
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


def soak(path, seconds, period_us):
    """One long run with the trigger going: count breaks in each sensor's own sequence number."""
    with serial.Serial(path, 115200, timeout=0.05) as port:
        port.write(b"\n")
        time.sleep(0.2)
        port.reset_input_buffer()
        port.write(f"STREAM 41 {period_us} 3200\n".encode())
        start = kept = time.monotonic()
        last, breaks, counts, times, lost, previous, edges = {}, {}, {}, {}, 0, None, 0
        tail, acknowledged = b"", False
        while time.monotonic() - start < seconds:
            *lines, tail = (tail + port.read(16384)).split(b"\n")
            if time.monotonic() - kept > 0.25:
                port.write(b"KEEP 41\n")
                kept = time.monotonic()
            for record in filter(None, map(parse_line, lines)):
                # Lines from before this run are still in the pipe; count from our own acknowledgement.
                acknowledged = acknowledged or (record.kind == "ACK" and record.fields[:1] == ("41",))
                if not acknowledged:
                    continue
                if previous is not None and record.boot == previous.boot:
                    lost += (record.message - previous.message - 1) % (1 << 32)
                previous = record
                edges += record.kind == "EDGE"
                if record.kind != "IMU":
                    continue
                name, at, number = record.fields[0], int(record.fields[1]), int(record.fields[2])
                counts[name] = counts.get(name, 0) + 1
                if name in last and (number - last[name]) % 256 != 1:
                    breaks[name] = breaks.get(name, 0) + 1
                if name in times:
                    gap = at - times[name][0]
                    times[name] = (at, max(times[name][1], gap))
                else:
                    times[name] = (at, 0)
                last[name] = number
        port.write(b"STOP 41\n")
    bad = lost or not counts or not acknowledged
    print(f"{seconds:.0f} s with the trigger at {period_us} us: edges {edges}, controller messages lost {lost}")
    for name in sorted(counts):
        rate = counts[name] / seconds
        print(f"  {name}: {counts[name]} samples, {rate:.1f} Hz, sequence breaks {breaks.get(name, 0)}, "
              f"longest gap {times[name][1]} us")
        bad = bad or breaks.get(name, 0)
    print("ok" if not bad else "FAIL")
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", default=None)
    ap.add_argument("--starts", type=int, default=10)
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--min-hz", type=float, default=150.0)
    ap.add_argument("--soak", type=float, default=0, help="one long run of this many seconds instead")
    ap.add_argument("--period-us", type=int, default=11111)
    args = ap.parse_args()
    path = args.port or glob.glob("/dev/serial/by-id/usb-Espressif*")[0]
    if args.soak:
        return soak(path, args.soak, args.period_us)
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
