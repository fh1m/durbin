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
| The bridge holds the newest image until the next trigger; a JPEG belongs to the exposure after the one its USB stamp suggests | prototype (shutter-width correlation 0.914 to 0.997); not optical proof |
| 800x600 corrupts USB buffers | prototype |
| Both cameras report serial `01.00.00`; only the USB port tells them apart | measured here 2026-12-09 |
| Trigger pulse at least 3 ms; trigger and strobe pins 1.8 V; exposure must be manual in trigger mode | manual |

## Controller

| finding | standing |
|---|---|
| Firmware 1.1.0 answers MANIFEST and CLOCK; capture clock 80 MHz; no message lost in 5 s at 120 Hz with the host reading | measured here 2026-12-09 |
| Strobe input L is the camera on the vehicle's "forward" port | measured here 2026-12-09. The prototype saw the opposite on another host: the mapping follows the ports, so identify it at start-up |
| **The inertial unit reports stage 5 (configured) and sends nothing**: 9 interrupts since boot, interrupt line high, zero IMU records | measured here 2026-12-09. The prototype logged the same as intermittent, cause unknown. Suspect: the BNO08x's I2C clock stretching |
| 256 Hz accelerometer and 200 Hz gyro when it runs | prototype |

## Not known

- Which JPEG belongs to which exposure, proved by a time code in the picture.
- Any stereo calibration that holds: the prototype's residual was 2 to 8 px vertical.
- Camera-to-inertial rotation, offset and time offset.
- Anything through a housing window, or in water.
