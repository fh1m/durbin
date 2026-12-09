# Durbin

A hardware-triggered stereo-inertial camera head: two global-shutter cameras exposed by one
electrical pulse, both exposures timestamped at the sensor, and an inertial unit on the same
clock. It stands alone, like a ZED or a VersaVIS, and is also the forward eyes of the Mongla
vehicle.

**State, 2026-12-09.** Synchronised capture and inertial samples **run today** on the bench,
and frame identity is proved at 30 Hz. Calibration, depth and odometry are **not done yet**. Nothing has been in water.

| part | what |
|---|---|
| cameras | 2 x DECXIN 2M-2159V2 (onsemi AR0234, global shutter, USB 2.0 UVC), trigger and strobe pins at 1.8 V |
| controller | Seeed XIAO ESP32-S3: one trigger output, loopback and two strobe captures at 80 MHz |
| inertial | BNO08x on I2C with interrupt and a reset line. The SPI wires are there, but the unit is strapped for I2C |
| host | anything with V4L2 and a serial port; measured on a Raspberry Pi 5 |

## What is measured

On the vehicle computer, 1280x720 MJPG, exposure asked 600 us (`tools/trigger_check.py`):

| trigger period | triggers | exposures, each camera | USB frames, each | exposure | trigger to exposure | right minus left |
|---|---|---|---|---|---|---|
| 33 333 us (30 Hz) | 152 | 152 | 152 | 604 us | 1 276 us | 0 us |
| 8 328 us (120.08 Hz) | 598 | 598 | 598 | 603 to 604 us | 1 276 to 1 347 us | -1 to 0 us |

The cameras start an exposure on every pulse only when the period is at least the exposure
plus 9 440 us: 99 Hz at 600 us of exposure, 87 Hz at 2 ms, 74 Hz at 4 ms. At 120 Hz they run
on their own 8 328.10 us frame, and the controller holds the trigger in step with it: twelve
minutes, 86 456 of 86 456 exposures on each camera, each between 1 149 and 1 401 us after its
pulse. That holds up to about 1.8 ms of exposure; above it the cameras give 60 pictures
a second at 120 Hz, though the strobe still fires on every pulse. The inertial unit ran ten minutes beside a 90 Hz trigger with no sample lost
(256 Hz acceleration, 200 Hz rotation).

Which picture belongs to which exposure is proved at 30 Hz from the pictures themselves
(`tools/frame_identity.py`), and every frame is named in hardware: its camera's own exposure time, fitted to the controller's strobe edges, puts frame k on strobe k to half a microsecond (`durbin/sync.py`). [`docs/findings.md`](docs/findings.md) has every finding with its standing.

## Layout

```
firmware/durbin_firmware/   the controller (Arduino, ESP32-S3)
firmware/imu_probe/         bench probe: which bus the inertial unit answers on (ESP-IDF)
durbin/protocol.py          the serial lines, parsed and checksummed
durbin/timing.py            edges to exposures, delays and stereo skew
durbin/identity.py          pictures matched to exposures, checked by brightness
durbin/link.py              the controller's serial link: leases, resets, re-asks
durbin/sync.py              each camera's clock fitted to its strobes: frame k is strobe k
durbin/capture.py           frames straight from V4L2 with their camera PTS (stdlib only)
durbin/stereo.py            live stereo pairs of one exposure, on the controller clock
durbin/rig.py               Durbin as one device: pairs and inertial samples on one clock, kept streaming
durbin/feed.py              every USB device read in a real-time process of its own; a camera off the bus is brought back
durbin/clock.py             the vehicle computer's clock placed on the controller's, from when lines arrive
durbin/inertial.py          every inertial sample there, in order, by the sensor's own counter
durbin/bridge.py            the AR0234's registers through the camera bridge's vendor interface
tools/trigger_check.py      run the trigger against real cameras and grade it
tools/frame_identity.py     prove which picture is which exposure (needs OpenCV)
tools/period_sweep.py       which trigger periods every camera follows
tools/trigger_window.py     the trigger regimes and the long run, as an experiment
tools/imu_check.py          restart the controller N times and grade the inertial rates
tools/sync_check.py         both cameras and the IMU live: every frame on its strobe, every strobe counted by both sensors, no sample lost
tools/sensor_regs.py        read, dump or set a camera's sensor registers (volatile; OTP refused)
tools/aprilgrid.py          a Kalibr AprilGrid as an exact-size PDF and its target file (needs OpenCV)
tests/                      hardware-free
docs/findings.md            what is known, and how well
docs/plan.md                from a synced pair to depth the vehicle can trust, phase by phase
docs/prior-work.md          the prototype this replaces, and what to reuse from it
docs/stack.md               every layer above timing: open code or ours, and the measurement that decides
```

## Run

```sh
arduino-cli compile --fqbn esp32:esp32:XIAO_ESP32S3:USBMode=hwcdc firmware/durbin_firmware
python3 -m pytest -q tests
tools/imu_check.py
tools/trigger_check.py --left /dev/video2 --right /dev/video0 --period-us 8328
tools/sync_check.py --seconds 600
tools/sync_check.py --seconds 60 --drop-left 20   # a camera off the bus mid-run; sudo -n for its USB switch
```

The host needs only Python 3.10 or newer and `pyserial`, plus `v4l2-ctl` for the check tool.

## Wiring (revision 2.1)

| net | pin | parts |
|---|---|---|
| trigger out | GPIO4 | 4.8 k in series, 10 k to ground at each camera: 1.68 V at camera pin 3 |
| trigger loopback | GPIO7 | from GPIO4 through 100 ohm |
| strobe, each camera | GPIO1, GPIO2 | camera pin 4 through 4.8 k to a 2N2222 base (10 k to ground); collector pulled to 3.3 V by 10 k. Inverting: exposure start is the falling edge |
| inertial | GPIO5 SCL, GPIO6 SDA, GPIO44 interrupt, GPIO8 reset | GPIO3 held high; GPIO43 and GPIO9 are wired but unused: the unit is strapped for I2C |

**Key point:** the cameras are slaved to the pulse only at 99.5 Hz and slower (period at
least 9 450 us plus the exposure). At 120 Hz they run on their own timer, kept in step, and
re-time themselves every 110 s with one short exposure; `docs/findings.md`, Trigger regimes.

**Warning:** put the cameras in their 120 fps mode before triggering; at 30 fps the exposure
and the strobe pin are not exact. And the camera pins are 1.8 V logic. Never drive them from 3.3 V directly.
