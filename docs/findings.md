# Findings

Each row says where it stands: **measured here** (this repository's tools, on the vehicle
computer, date given), **manual** (the vendor's documents), or **prototype** (the earlier
project's ledger, not reproduced; treat as a lead).

## Cameras

| finding | standing |
|---|---|
| UVC `backlight_compensation` is the trigger mode: 0 free running, 2 hardware pulse | manual; measured here 2026-12-09 |
| Modes 1 (software, rate from `hue`) and 3 (one frame per write of 100 to `hue`) deliver **no frames** | measured here 2026-12-09, against the manual |
| In mode 2 with no pulses the camera delivers nothing; settings persist across power | measured here 2026-12-09 |
| Free running at 1280x720 MJPG: 120.23 fps each | measured here 2026-12-09 |
| The strobe output works free running too: one camera at 60 fps under auto exposure showed 16 656 us periods and 8 298 us exposures | measured here 2026-12-09 |
| One pulse exposes both cameras within 1 us of each other (electrical) | measured here 2026-12-09, 598 pairs |
| Trigger to exposure: 1 276 us at 30 Hz; 1 276 to 1 347 us at 120 Hz. The manual says 1 456 | measured here 2026-12-09 |
| Exact exposure through `sharpness` (bit 15 clear: microseconds), written on a running stream: 600 asked, 603 to 604 measured | measured here 2026-12-09 |
| Exposure preset `exposure_time_absolute` 39 gives 800 to 801 us | measured here 2026-12-09 |
| A period of 8 328 us holds every exposure: 598 of 598, and 598 USB frames | measured here 2026-12-09, 5 s |
| Written before the stream starts, the exact exposure word is accepted and ignored | prototype |
| 8 340 us gives 104 exposures of 120; 10 050 us gives half; 11 111 us gives all | prototype. Odd enough to need its own sweep |
| **Each picture is its own exposure's.** With the trigger at 30 Hz and the exposure stepped between 407 and 2 385 us, every picture's brightness is that of the exposure nearest it in time, as the strobe pin measured it: 0 disagreements on both cameras in 6 of 6 runs, against 7 per run for the exposure before; no exposure without a picture and none with two | measured here 2026-12-09, `tools/frame_identity.py` |
| The same without any clock mapping: the first picture at a new exposure reached the host 19 to 24 ms after the exposure write began, with no old-exposure picture between, and triggers are 33.3 ms apart. So a picture is not held until the next trigger | measured here 2026-12-09. **Against the prototype**, which had each JPEG belonging to the exposure after the one its USB stamp suggests |
| The first two exposures after the stream starts gave no picture when OpenCV captured (6 of 6 runs); `v4l2-ctl` counted a frame for every trigger | measured here 2026-12-09. Not explained; match by time, never by counting from the start |
| **The camera must be in its 120 fps mode.** Left at 30 fps (what OpenCV does unless told), the exposure word is not exact (400 asked gave 603 us, preset 39 gave 1 128), the strobe pin is silent at 2 400 us while the pictures do brighten, and other values give 3 226 and 2 460 us alternating. At 120 fps every value from 100 to 6 000 us asked gave its own width on every trigger (112 to 5 959 us) | measured here 2026-12-09 |
| Proved only at 30 Hz triggers. At 120 Hz the same match has not been run | open |
| 800x600 corrupts USB buffers | prototype |
| Both cameras report serial `01.00.00`; only the USB port tells them apart | measured here 2026-12-09 |
| Trigger pulse at least 3 ms; trigger and strobe pins 1.8 V; exposure must be manual in trigger mode | manual |

## Controller

| finding | standing |
|---|---|
| Firmware 1.1.0 answers MANIFEST and CLOCK; capture clock 80 MHz; no message lost in 5 s at 120 Hz with the host reading | measured here 2026-12-09 |
| Strobe input L is the camera on the vehicle's "forward" port | measured here 2026-12-09. The prototype saw the opposite on another host: the mapping follows the ports, so identify it at start-up |
| With firmware 1.1.0 the inertial unit was silent: configured (stage 5) with no samples, then stage 3 after each of five controller reboots | measured here 2026-12-09 |
| **Cause: firmware 1.1.0 never resets the unit.** Pulsing its reset line low for 20 ms and releasing it wakes it in 100 ms, and its first I2C packet is the 276-byte advertisement: **97 of 97** resets | measured here 2026-12-09, `firmware/imu_probe` |
| **SPI cannot be selected on this board.** The unit answered on I2C at 0x4b with the mode pin driven low, driven high, floating and pulled down, and never on SPI: 0 of 97. It is strapped for I2C in hardware (PS1 and PS0 low); GPIO9 does not move PS0. SPI needs both straps tied high on the breakout | measured here 2026-12-09, `firmware/imu_probe` |
| Reset must be released, not driven high: an earlier probe that drove it high, with the address pin also driven, never saw the unit wake. Which of the two mattered is not isolated | measured here 2026-12-09 |
| **Firmware 1.2.0 resets the unit by its reset line at start-up: 10 of 10 controller restarts gave samples**, the first 215 ms after boot, accelerometer 263 Hz and gyro 205 to 206 Hz, no message lost | measured here 2026-12-09, `tools/imu_check.py` |
| With the inertial unit streaming, the trigger at 120.08 Hz still gives 599 of 599 exposures and USB frames per camera and loses no controller message (about 1 200 lines a second) | measured here 2026-12-09, `tools/trigger_check.py` |
| A controller that nobody reads drops its own lines: 2.5 s unread cost about 880 messages. A host must read continuously or count loss only from its own request | measured here 2026-12-09 |
| At rest the accelerometer reads about -9.8 m/s2 on its Y axis: the unit's Y points up as mounted on the bench | measured here 2026-12-09. Axes against the cameras are not measured |

## Clock against the host

| finding | standing |
|---|---|
| Mapping the controller clock to the host by `CLOCK` round trips over USB, with the inertial stream running: 400 of 400 answered, round trip 2.1 ms at best, 5.7 ms median, 25 ms worst | measured here 2026-12-09 |
| Residual of the mapping after removing drift (7 ppm): 1.1 ms standard deviation over every probe (worst 6.6 ms); 0.5 ms (worst 0.85 ms) keeping only the fastest quarter | measured here 2026-12-09. A scratch script, not yet a tool in this repository |
| So anything stamped on the controller is known on the host clock to about half a millisecond, and no better, without a wire | follows from the row above |

## Not known

- Frame identity at 120 Hz triggers (proved at 30 Hz, by exposure steps seen in the pictures).
- Any stereo calibration that holds: the prototype's residual was 2 to 8 px vertical.
- Camera-to-inertial rotation, offset and time offset.
- Anything through a housing window, or in water.
