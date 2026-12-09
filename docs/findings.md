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
| A period of 8 328 us gives an exposure and a USB frame for every trigger: 598 of 598 in 5 s, 86 450 of 86 450 in 12 minutes. How it does so is under Trigger regimes | measured here 2026-12-09 |
| Written before the stream starts, the exact exposure word is accepted and ignored | prototype |
| **Each picture is its own exposure's.** With the trigger at 30 Hz and the exposure stepped between 407 and 2 385 us, every picture's brightness is that of the exposure nearest it in time, as the strobe pin measured it: 0 disagreements on both cameras in 6 of 6 runs, against 7 per run for the exposure before; no exposure without a picture and none with two | measured here 2026-12-09, `tools/frame_identity.py` |
| The same without any clock mapping: the first picture at a new exposure reached the host 19 to 24 ms after the exposure write began, with no old-exposure picture between, and triggers are 33.3 ms apart. So a picture is not held until the next trigger | measured here 2026-12-09. **Against the prototype**, which had each JPEG belonging to the exposure after the one its USB stamp suggests |
| The first two exposures after the stream starts gave no picture when OpenCV captured (6 of 6 runs); `v4l2-ctl` counted a frame for every trigger | measured here 2026-12-09. Not explained; match by time, never by counting from the start |
| **The camera must be in its 120 fps mode.** Left at 30 fps (what OpenCV does unless told), the exposure word is not exact (400 asked gave 603 us, preset 39 gave 1 128), the strobe pin is silent at 2 400 us while the pictures do brighten, and other values give 3 226 and 2 460 us alternating. At 120 fps every value from 100 to 6 000 us asked gave its own width on every trigger (112 to 5 959 us) | measured here 2026-12-09 |
| At 120 Hz with the lock, pictures cannot be named by host arrival time: arrival minus exposure start runs as a sawtooth from 4.2 to -0.5 ms, half a period, so nearest-in-time put 13 % of pictures on the wrong exposure. By count they can: one offset explained all 954 pictures on both cameras (8 s), the same for left and right, and all 7 198 on the right camera in 60 s | measured here 2026-12-09, `tools/frame_identity.py` |
| What the offset means is not settled. By count, picture k shows the exposure width the strobe reported for trigger k + 2, at 30 Hz as at 120 Hz. By time, picture k arrives just after trigger k + 1 begins (1.3 ms after it at 30 Hz, too soon to be that trigger's own 2.4 ms exposure), and the last trigger's picture arrives only about 1.8 s after the stream stops. One account fits all three: the camera releases picture k when trigger k + 1 arrives, and the sensor applies a new exposure two frames after the strobe shows it. Settled since by hardware time (below): picture k is strobe k, and the two-frame shift is the sensor's register latency, which onsemi documents for the AR0234's double-buffered registers (AND9812: an update takes effect in frame N+2) | measured here, with the vendor's note |
| **Every frame carries the camera's own exposure time, and it names the exposure exactly.** The UVC payload header metadata (`/dev/video1` and `/dev/video3`, format `UVCH`) holds a PTS on every frame and an SCR on every USB packet; the camera clock runs at 48 MHz. Fitted to the controller's strobe edges, frame k is strobe k on both cameras: worst residual 0.1 us over 799 frames at 90 Hz slaved, 0.5 us over 800 frames at 120 Hz with the lock; the camera clock runs 65 ppm from the controller's. The PTS reproduces the stream's two anchor gaps (33.33 and 36.46 ms), so the match is unique: the next best alignment is 25 to 28 ms off. A lost frame would show as a doubled PTS step and a strobe with no frame | measured here 2026-12-09, cameras in trigger mode, raw V4L2 capture |
| `durbin.sync` on those two recordings: locked on the first 60 frames, then every frame placed on its strobe (800 of 800 per camera at 120 Hz, worst residual 0.56 us; 799 of 799 at 90 Hz, 0.08 us), none lost, and every left frame paired with its right, strobes 0 to 1 us apart | measured here 2026-12-09, offline on the recorded data; the live capture path is not built |
| Ten minutes live at 120 Hz with the lock: 72 037 of 72 037 frames placed on each camera, none lost or refused, worst residual 0.56 us, 72 037 pairs, none across exposures. The live pairer (`durbin.stereo`) gave exactly the offline check's exposures on every run; a frame hidden inside its lock window made it report the failure, ask the stream again and lock on the new one | measured here 2026-12-09 |
| A stopped camera keeps its last exposure and delivers it first when streamed again, so a run's first frame need not be its first strobe's. Up to four such leading frames are skipped at the lock, by one rule in `durbin.sync`, live and offline alike | seen here 2026-12-09 |
| Live, through `durbin.capture` (raw V4L2, video and metadata paired by sequence) and `tools/sync_check.py`: 20 s at 120 Hz with the lock, 2 393 of 2 393 frames placed per camera, none lost or refused, worst residual 0.57 us, 2 393 pairs, none across exposures. One left frame thrown away on purpose (`--discard 1000`) was named, lost at strobe 1000, and no pair went wrong | measured here 2026-12-09 |
| The kernel's own buffer timestamps (`ts-src-soe`) are no better than arrival times: 8.007 ms median spacing for an 8.328 ms trigger, up to 12 ms | measured here |
| In free-running mode (`backlight_compensation=0`) the cameras ignore the trigger and expose every 8.33 ms; the strobe still marks each exposure | measured here |
| Identity read from the pictures depends on the scene: in the 60 s run the left camera's brightness stayed near 28.7 for long stretches at both exposures (the light changed) and the check was refused, with no picture lost (every arrival 8 ms apart). The vehicle needs identity that does not: the V4L2 buffer sequence number against the strobe count, and the UVC payload timestamps | measured here; the counter path is not built |
| 800x600 corrupts USB buffers | prototype |
| Both cameras report serial `01.00.00`; only the USB port tells them apart | measured here 2026-12-09 |
| Trigger pulse at least 3 ms; trigger and strobe pins 1.8 V; exposure must be manual in trigger mode | manual |

## Trigger regimes

Measured on both cameras at 1280x720, 120 fps mode (`tools/period_sweep.py`,
`tools/trigger_window.py`, 2026-12-09). The camera is not simply slaved to each pulse. Counting
from the last pulse it accepted:

| the next pulse arrives | what the camera does |
|---|---|
| up to 9 580 us later | **kept running.** The exposure starts 9 604 us after the accepted pulse (1 276 + its own 8 328 us frame), whenever this pulse arrived. Measured at every 20 us from 8 200 to 9 580 |
| from 9 600 us until the exposure time plus 9 420 us | **dropped.** No exposure, no strobe. With an exposure of 5 900 us or more the camera's own second frame falls inside this window, and then the exposure starts 17 932 us after the accepted pulse (1 276 + two frames) instead |
| the exposure time plus 9 440 us, or later | **slaved.** The exposure starts 1 276 us after this pulse, every time. Shortest slaved gap measured: 10 040 us at 600 us exposure, 11 420 at 2 000, 13 420 at 4 000, 15 300 at 5 900, 17 400 at 8 000 (100 us steps for the last) |

What follows from it:

| finding | standing |
|---|---|
| A steady train is followed at 8 328 us and from 10 050 us up (10 500, 11 111, 12 000, 14 000, 16 667, 20 000, 25 000, 33 333 all gave 120 of 120 or every pulse sent). It is not followed at 8 340 to 9 000 or at 10 000 us: exposures 107, 90, 96, 96, 80 and 60 of 120 | measured here. The model predicts each; 8 340 loses one exposure every 106 pulses |
| 9 500 us gave 120 of 120 and the model does not say why | measured here, unexplained |
| Below 8 328 us the exposures happen and frames are lost: 111, 115, 118 of 120 at 8 200, 8 250, 8 300 | measured here |
| **At 8 328 us the cameras run on their own timer and re-time themselves about every 110 s.** The trigger-to-exposure delay climbs 13.7 us a second from 1 276 to 2 775 us, then snaps back. At the snap one exposure is cut to 427 us (of 604) and one frame interval is 6 829 us. Both cameras climb together: right minus left stayed within 1 us between snaps | measured here, 12 minutes, 6 snaps |
| In one of 7 snaps seen the two cameras snapped one frame apart: one pair 1 499 us out of step | measured here. `durbin.timing.suspect_pairs` flags both kinds from the strobes |
| From 10 050 us up (99.5 Hz and slower, at 600 us exposure) the delay is 1 276 us on every pulse and nothing re-times: 5 401 of 5 401 at 11 111 us and 3 581 of 3 581 at 16 667 us, one minute each, right minus left 0 us on every pair | measured here, firmware 1.3.0 |
| The prototype had 10 050 us giving half the exposures and 8 340 giving 104 of 120 | not reproduced as stated: here 10 000 us gives half and 10 050 all; 8 340 gave 107 |

**The rate limit depends on the exposure.** The camera takes a trigger again about 8 164 us
after its exposure ends, so the shortest period that is slaved is the exposure plus 9 440 us
(`durbin.timing.min_slaved_period_us`):

| exposure | shortest slaved period | highest slaved rate |
|---|---|---|
| 600 us | 10 040 us | 99.6 Hz |
| 1 670 us | 11 110 us | 90 Hz |
| 2 000 us | 11 440 us | 87 Hz |
| 4 000 us | 13 440 us | 74 Hz |
| 6 000 us | 15 440 us | 65 Hz |
| 8 000 us | 17 440 us | 57 Hz |

Checked with steady trains, 30 s each: at 4 000 us exposure a 13 500 us period gave 2 223 of
2 223 exposures at 1 276 us and a 13 300 us period 1 129 of 2 256; at 2 000 us exposure
11 500 us gave 2 609 of 2 609 and 11 111 us (90 Hz) gave 1 350 of 2 698. So 90 Hz holds only
up to 1 670 us of exposure. The exposure a pool needs has not been measured.

**120 Hz, locked.** The camera's own frame is about 8 328.10 us: with the period set to
8 328 + k/64 us (firmware 1.4.0 makes k of every 64 pulses 1 us longer) the delay moved by
+12.4, +1.1, -0.8, -2.7 and -4.5 us a second at k = 0, 6, 7, 8, 9. Firmware 1.6.0 holds the
delay between 1 150 and 1 400 us by switching between k = 4 and k = 10, rewriting the pulse
pattern in place so no pulse is late.

| finding | standing |
|---|---|
| 12 minutes at 120 Hz with the lock: 86 456 of 86 456 exposures on each camera, 15 switches, delay 1 149 to 1 401 us, no re-timing, no short exposure, right minus left within 1 us on every pair. The unlocked run of the same length had 6 re-timings | measured here, 600 us exposure |
| Switching by restarting the pulse train instead left a 36 ms hole and a dropped exposure | measured here; not used |
| **120 Hz gives a picture for every pulse only up to about 1 800 us of exposure.** At 8 328 us: 597 pictures of 597 pulses at 1 000 us, 596 of 596 at 1 500, 597 of 597 at 1 800, 593 of 598 at 2 100, and from 2 200 us up exactly half (301 of 599 at 2 200 and 2 400, 300 of 597 at 2 700, 299 of 596 at 3 000, 300 of 597 at 5 900) | measured here, 5 s each, pictures counted by `v4l2-ctl` |
| In that half-rate case the strobe still fires on every pulse, 1 276 us after it and with no drift (14 408 of 14 408 in two minutes at 4 000 us), and each strobe is up to 177 us shorter than asked. **So a strobe is not proof of a picture**: count the pictures | measured here |
| In the slaved regime every pulse gives a picture of the exposure asked: 434 of 434 at 2 000 us and 11 500 us, 369 of 369 at 4 000 and 13 500, 326 of 326 at 5 900 and 15 400 | measured here, 5 s each |
| The lock at exposures other than 600 us, and over hours | not measured |

**Use.** Keep the trigger period at or above the exposure plus 9 440 us and every exposure is
where it was commanded, 1 276 us after its pulse. At 120 Hz use the lock (`STREAM req 8328
high 4 10`): the exposure is then within 130 us of 1 275 us after its pulse, and its strobe
still timestamps it exactly. 120 Hz is for exposures up to 1 800 us; above that the cameras
deliver 60 pictures a second whatever the trigger says.

## Controller

| finding | standing |
|---|---|
| Firmware 1.7.0 (on the controller now) watches its own loop and announces a stream it ended (below, Recovery). Firmware 1.6.0 adds the fractional period and the delay lock described under Trigger regimes. Firmware 1.3.0 streams at any period from 8 200 to 35 000 us (1.2.0 and before: 8 328 or 33 333 only). Firmware 1.1.0 answers MANIFEST and CLOCK; capture clock 80 MHz; no message lost in 5 s at 120 Hz with the host reading | measured here 2026-12-09 |
| Strobe input L is the camera on the vehicle's "forward" port | measured here 2026-12-09. The prototype saw the opposite on another host: the mapping follows the ports, so identify it at start-up |
| With firmware 1.1.0 the inertial unit was silent: configured (stage 5) with no samples, then stage 3 after each of five controller reboots | measured here 2026-12-09 |
| **Cause: firmware 1.1.0 never resets the unit.** Pulsing its reset line low for 20 ms and releasing it wakes it in 100 ms, and its first I2C packet is the 276-byte advertisement: **97 of 97** resets | measured here 2026-12-09, `firmware/imu_probe` |
| **SPI cannot be selected on this board.** The unit answered on I2C at 0x4b with the mode pin driven low, driven high, floating and pulled down, and never on SPI: 0 of 97. It is strapped for I2C in hardware (PS1 and PS0 low); GPIO9 does not move PS0. SPI needs both straps tied high on the breakout | measured here 2026-12-09, `firmware/imu_probe` |
| Reset must be released, not driven high: an earlier probe that drove it high, with the address pin also driven, never saw the unit wake. Which of the two mattered is not isolated | measured here 2026-12-09 |
| **Firmware 1.2.0 resets the unit by its reset line at start-up: 10 of 10 controller restarts gave samples**, the first 215 ms after boot, accelerometer 263 Hz and gyro 205 to 206 Hz, no message lost | measured here 2026-12-09, `tools/imu_check.py` |
| Ten minutes with the trigger at 90 Hz: 153 684 accelerometer samples (256.1 Hz) and 120 090 gyro samples (200.2 Hz), no break in either sequence number, no controller message lost. The longest gap between samples was 10.0 ms, about two periods | measured here 2026-12-09, `tools/imu_check.py --soak 600` |
| With the inertial unit streaming, the trigger at 120.08 Hz still gives 599 of 599 exposures and USB frames per camera and loses no controller message (about 1 200 lines a second) | measured here 2026-12-09, `tools/trigger_check.py` |
| A controller that nobody reads drops its own lines: 2.5 s unread cost about 880 messages. A host must read continuously or count loss only from its own request | measured here 2026-12-09 |
| At rest the accelerometer reads about -9.8 m/s2 on its Y axis: the unit's Y points up as mounted on the bench | measured here 2026-12-09. Axes against the cameras are not measured |

## Defects seen and not explained

| what | standing |
|---|---|
| The controller stopped sending anything, once, some time after two one-minute streams; USB stayed up and a reset through the serial bridge recovered it. The same sequence run again did not repeat it | seen once 2026-12-09, firmware 1.3.0. A host must treat silence as a fault and reset |
| A read from the controller's port raised "readiness to read but returned no data", once, during a frame-identity run | seen once 2026-12-09, firmware 1.2.0 |
| A capture process left behind by a killed tool held both cameras: the next run saw every trigger and exposure and no frames | found and fixed 2026-12-09 (`durbin/cleanup.py`); killing a tool mid-run now leaves none |
| **The controller's USB link to the vehicle computer drops and comes back, and the controller does not restart.** Seen 2026-12-09 with the port held open and idle: after 53 s the kernel logged a disconnect, `Cannot enable. Maybe the USB cable is bad?`, `device not accepting address, error -71` and a port power cycle, then the device again; the boot identifier and the inertial unit's interrupt count carried straight on. Four minutes afterwards without one. A tool reading at that moment fails with a serial error, and a running `STREAM` stops when its lease is not renewed. `STATUS` now ends with the reset reason (firmware 1.6.1) so a restart can be told from a link drop. The earlier 'no output until reset' may be the same thing. | seen here; cable, connector or port not determined |
| `durbin.link` keeps a stream alive across a drop or a restart: it reopens the port, renews the lease and asks for the stream again. Tested with fakes; on the controller, a reset at 20 s into a one-minute 90 Hz stream cost 38 pulses (0.4 s) and the stream resumed by itself. Ten minutes at 90 Hz through it: 53 997 pulses, no drop. Every stream start shows one gap of about 36 ms after its first pulses | measured here, `tools/stream_soak.py` |

## Recovery

What the controller and `durbin.link` do when something stops, each forced on the controller on Kutum, 2026-12-09, firmware 1.7.0, streaming at 90 Hz (`STREAM 41 11111 3200`).

| fault, forced how | what happens | cameras dark |
|---|---|---|
| The loop hangs (`HANG`, a bench command that stops feeding the watchdog) | The task watchdog resets the chip after 1 s, which stops the looping trigger; `STATUS` gives reset reason 6. The link finds the new boot and asks for the stream once | 1.56 s, with the host's own reset switched off |
| The same, with the host's reset on | The host hears nothing for 1 s and resets the controller through RTS (reason 11), a moment before the watchdog would | 1.62 s |
| The host stops reading for 1.2 s | The controller's buffer fills, it ends the stream and says so, `EVENT stream_end,41,tx_drop`, once the buffer has room; the link asks again, no reset | 1.03 s, most of it the stall itself |
| A stream ends and its end is not heard | Records alone do not prove a stream, because the inertial unit talks without one. A second with records and no trigger edge gets the stream asked again; a second more and the controller is reset | tested with fakes (`tests/test_link.py`) |

Before 1.7.0, one lost edge latched the controller: every later `STREAM` was refused until a restart. Now only edges lost during a stream end that stream, and a new one may start.

## Clock against the host

| finding | standing |
|---|---|
| Mapping the controller clock to the host by `CLOCK` round trips over USB, with the inertial stream running: 400 of 400 answered, round trip 2.1 ms at best, 5.7 ms median, 25 ms worst | measured here 2026-12-09 |
| Residual of the mapping after removing drift (7 ppm): 1.1 ms standard deviation over every probe (worst 6.6 ms); 0.5 ms (worst 0.85 ms) keeping only the fastest quarter | measured here 2026-12-09. A scratch script, not yet a tool in this repository |
| So anything stamped on the controller is known on the host clock to about half a millisecond, and no better, without a wire | follows from the row above |

## Starving the host

| finding | standing |
|---|---|
| A capture loop held 65 ms in every 75 for 2 s made both camera bridges restart their sensors: the sensor frame counter 0x303A fell back to 0xFFFF or 0 several times a second, and a restarted sensor exposed with no strobe (one such frame was refused). A single 100 ms stall did not (10 frames lost as driver gaps, counter steady), and register reads from another process, even back to back, do not. The mechanism is the next row's idle trigger, not the starved host itself | measured, 2026-12-09; mechanism below |
| A bridge restarts its sensor at every new stream: with the host reading throughout, a pause of the trigger of 0.05, 0.1, 0.2, 0.4, 0.7, 1.0 or 1.5 s each time read 0xFFFF from the sensor during the pause and a counter started again after it, on both cameras. Every configured register, exposure included, read the same after three new streams as before. From 0xFFFF the counter then follows the strobes second by second (127 or 128 a second on both). Correction: PR 14 read "the counters run on" across a relock, but its first counter read came after the relock, so no read spanned one. A relock's STOP then STREAM is refused while the old stream drains (`stream_unavailable`); the link asks again when the controller says the drain is done (`DONE pulse_train`), which brings the trigger back in about 30 ms instead of the one-second watchdog | measured with the trigger paused on purpose, 2026-12-09 |
| The same starvation makes the controller end its trigger stream with `stream_end tx_drop`: its USB serial buffer overflowed because the host stopped reading. Seven times in 3 s, each re-asked by the link | measured, 2026-12-09 |
| The live pairer threw its lock away at every new stream and lost 60 frames relocking each time. A lock is the line between two clocks that run on through a new stream, so `StereoSync.restream()` now keeps it; the offline check had placed every frame across the same seven restreams within 0.67 us | measured, then fixed and tested (`tests/test_stereo.py`), 2026-12-09 |
| Reading each device in its own thread (`durbin.feed.Feed`) protects against a consumer that sleeps: 10 s of a 65-in-75 ms sleep lost nothing, 0 restreams. It does not protect against a consumer that holds the interpreter lock: the same 10 s as a pure-Python spin cost 174 and 185 frames, with the threads stalled 32 to 34 ms against a 2.2 ms producer | measured on Kutum and in `tests/test_feed.py`, 2026-12-09 |
| Ten minutes at 120 Hz with all four cores held by busy processes and a 1.5 s spinning consumer at 100 s: 72 045 frames per camera, every one placed on its own strobe (worst 0.56 us), 72 045 pairs, none of different exposures, 0 lost, 0 restreams, the two sensors set alike | measured, 2026-12-09 |
| A camera taken off the bus for a second (`--drop-left`, its USB `authorized` switch) is reported, brought back in trigger mode by the capture process, and relocked alone on the next stream: 4 591 pairs, 0 of different exposures, its 11 missing exposures named by strobe, the other camera's lock untouched. Both sensors restart at the new stream that relocks it, as at any new stream, and their counters then agree with the strobes exactly (next rows) | measured, 2026-12-09 |
| Each sensor counts every strobe, including after a camera came back: placed on the controller clock, every read of FRAME_COUNT on both sensors admits one delay from a strobe to the count's step, 14.2 to 19.8 ms, over four 180 s and two 600 s runs with all cores busy (the 600 s runs cross the counter's 16-bit wrap, 599 reads per sensor), camera drops, and about 45 clean 30 s runs, with one exception still open (*Not known*). One exposure missed or added moves a read's range by a whole 8.3 ms period; a missed exposure injected into the left sensor's reads after its fourth emptied its range and failed the check. The read is placed by its one I2C transfer (`Sensor.read_timed`, about 7.5 ms of the four transfers' 22 ms), and the controller clock by `durbin.clock.ClockMap`: the lower envelope of host arrival minus controller time, per second, a line through the ten seconds around each instant, points read over 5 ms late dropped | measured, 2026-12-09 |
| Explained: the counters "4 to 7 short of the strobes" after a camera came back (PR 14, and four reads that disagreed in a ten-minute loaded run) were the measurement. The strobes were counted as the main process took them, which lagged the controller by up to a second while it relocked a camera or was starved, while the counter was read live. Stamped where the capture process reads the link (`('record', r, host_us)`) and compared by time, the same events agree | measured, 2026-12-09 |
| A controller line left from the previous run, read 6.7 s after its edge, bent a one-line clock fit by over a second at the start of the next run and failed both sensors' counts there, in one of four loaded runs; the frames were all placed (21 614 of 21 615 strobes, 0 lost). Late points are now dropped and the check counts only lines after its own acknowledgement; the saved run rescored with one delay, 13.3 to 20.3 ms. Over 180 s the host's clock against the controller's strayed from one line by up to 0.6 ms, so the line is also fitted locally | measured, 2026-12-09 |
| A run killed outright (SIGKILL, or a timeout) left its forked capture process holding all four video nodes, so the next run could not open the cameras (EBUSY). The capture process now ends when its parent does, without waiting to flush a queue nobody reads, taking the parent's PID before the fork (a parent killed at once was otherwise missed) | measured on Kutum, then fixed and tested (`tests/test_feed.py`), 2026-12-09 |
| The loaded three-minute check itself starved the Pi: it kept every live pair, each holding both JPEG images, about 30 MB/s, until memory ran out (journald was killed by its own watchdog, the run printed nothing). It keeps the pair times only; memory stays flat | measured, 2026-12-09 |
| The fused reports' longest gaps (11.8 ms accelerometer at a 3.9 ms period, 10.1 ms gyroscope at 5 ms, seen with and without load) are the sensor's own output schedule: the sequence numbers either side are consecutive, and the raw reports on the sensor's own clock stay evenly spaced through the gap (longest raw gap over 600 s: 12.4 ms at 7.8 ms, 10.9 ms at 10 ms). The check therefore fails on a broken sequence or a raw gap over three raw periods, not on a fused gap; its old three-period bar on fused gaps sat on this schedule and failed a ten-minute run | measured, 2026-12-09 |
| The inertial unit beside both cameras: accelerometer 256 Hz and gyroscope 200 Hz, 0 samples skipped by the sensor's own counter, longest gap 11.6 ms; 0 controller lines lost; ten cold starts, first sample at 227 to 235 ms, 263 and 205 Hz | measured, 2026-12-09 |
| The controller's IMU sample times against the BNO08x's own hardware timestamp (its raw reports): within 209 us at worst, p99 166 us; the sensor clock runs 111 ppm slow of the controller's, steadily. The sensor does not sample on a fixed grid: its own clock shows spacings of 7.1 to 8.5 ms at a 7.8 ms rate, so a count of samples is no clock to judge times by (a straight line through the count read a "9 ms jitter" that was the sensor's spacing) | measured, 2026-12-09 |
| Rarely, two or three times in ten minutes, the fused reports carry a time equal to or up to 114 us before the one sent before them, while the raw reports never do. The rig drops them before a consumer sees them (`durbin.rig`, tested); a step back over 500 us fails the check | measured, 2026-12-09 |
| Capture in a process of its own (`durbin.feed.CaptureProcess`, SCHED_FIFO 5, below the board manager's 10; 16 V4L2 buffers): with a pure-Python spinning consumer and all four cores held by busy processes, a 1.5 s stall lost nothing in two runs (1193 and 1195 of 1194 and 1196 strobes, the last waiting for its successor; 0 driver gaps, 0 restreams). A consumer that cannot keep up for 10 s loses only what passes its two-second backlog, counted, never a misnamed frame | measured, 2026-12-09 |

## Not known

- Frame identity at 120 Hz triggers (proved at 30 Hz, by exposure steps seen in the pictures). `frame_identity.py --period-us 8328` cannot decide it: the two exposures it steps between must both be under 1 800 us, and the vehicle computer's read times scatter by more than one 8.3 ms period.
- Any stereo calibration that holds: the prototype's residual was 2 to 8 px vertical.
- Camera-to-inertial rotation, offset and time offset.
- Anything through a housing window, or in water.
- Three rare events, each seen once since the counter check placed reads on the controller clock, each with its next measurement named:
  - The right sensor's counter once fell outside the delay every other read shares, in a clean 30 s run (1 in about 45 clean runs). That run was not saved; the misread of 0 (*The camera bridge*) is the likely cause, now read again. If one recurs after that fix, `--save` traces it read by read.
  - One fused gyroscope sample was stamped 3.9 ms late, a step back of 1 527 us, in 1 of about 112 runs (none in a further 70 runs of 30 s hunting it). The raw reports on the sensor's own clock were evenly spaced through it, so the sensor sampled on time; the packet was given a later interrupt edge, or the interrupt ran late. The per-packet `IMUT` lines (interrupt number and time, read start and end) are now saved to tell the two apart. Then 200 clean 30 s runs on main (firmware 1.8.0, 2026-12-10): 197 passed, and 3 failed on exactly this, one gyroscope sample stepping back 1 348, 1 121 and 656 us. No other fault in the 200. All three runs are kept whole on the vehicle computer with their `IMUT` lines; reading them is the next step.
  - Once in 30 runs (and in none of the 200 above), restoring the plain inertial reports read back `observe,0,0,0,0`: the setting was accepted but all four `sh2_getSensorConfig` queries came back empty, and the firmware does not report their error codes. The next run set and read back normally.

## The camera bridge

| finding | standing |
|---|---|
| The DECXIN camera's USB bridge is a Sunplus chip, USB 1bcf:2cd1, firmware revision 0235, UVC 1.00 on USB 2. It offers MJPEG up to 1920 x 1200 at 90 fps and uncompressed YUYV at lower rates | read from its descriptors, 2026-12-09 |
| Its vendor extension unit is unit 4 (GUID 63610682-5070-49ab-b8cc-b38558c4c58d, 25 controls). The selectors have the shapes of the protocol fwupd's sunplus-camera plugin uses for its sibling 1bcf:2ced: 2 bridge register address, 3 register value, 9/10/11/12 flash download, 14 flash read address, 22 a 64-byte flash read | probed read-only (GET_INFO, GET_LEN, GET_CUR), 2026-12-09 |
| The bridge's flash is 512 KiB (reads wrap there), read out of both cameras through selectors 14 and 22 only. The flash write selectors were never touched. Both copies are kept outside any repository. The two differ in 4 bytes, all inside a saved-settings record at 0x2C100 (hue 30, saturation 66, sharpness 1000, gamma 100, gain 180, exposure 39) | measured, 2026-12-09 |
| The core is an MCS-251 in source mode (Keil C251 code), not a plain 8051: code runs at 0x800000 (flash offset + 0x800000), reset jumps to 0x3CF1, and 923 `ECALL`s with 24-bit targets decode only that way. Ghidra 12.2's 80251 language decodes it after two fixes to its instruction file (a 16-bit displacement read as 24, and four loads given store semantics) | decoded, 2026-12-09 |
| The AR0234's set-up lives in the flash as 5-byte records: an op byte (00 write, FE wait in ms), then a 16-bit register and a 16-bit value. Five tables were found, including a full 1920 x 1200 window (x end 1927, y end 1207, line length 612). The records write 0x301A (reset and streaming) and 0x3064 (the sensor's embedded-data control: 0x1882, then 0x1982) | decoded, 2026-12-09 |
| Changing a control (hue, sharpness) does not rewrite that settings record, so setting the exposure every run does not wear the flash | measured, 2026-12-09 |
| The bridge registers 0x2C24 to 0x2C2C are its SPI flash controller, not I2C. The sensor's I2C masters are at 0x2600 (sensor 0) and 0x3600 (sensor 1): 0x2600 the slave address (0x20 here, the AR0234 at 0x10), 0x2602 go, 0x2603 mode, 0x2605 the byte count, 0x2610 on the data, 0x2650 bit 0 busy | decoded, 2026-12-09 |
| The vendor already exposes the sensor's registers: SET selector 4 is the register address; GET selector 5 runs an I2C read and leaves the value in RAM at 0x00F9 (its own reply is always zero); SET selector 5 runs an I2C write. Selector 0x19 picks sensor 0 or 1. SET 0x1A / GET 0x1B read four bytes of any bridge address; SET 0x1B writes them, and is never sent. Selectors 7 and 8 are a byte window onto the SPI flash command bytes (RAM 0x0ADC to 0x0AEA), and are never set | decoded, then confirmed live: `durbin/bridge.py`, `tools/sensor_regs.py`, 2026-12-09 |
| Read live: chip version 0x3000 = 0x0A56 on both cameras. A write of the test-pattern register 0x3070 read back 2 and turned the stream into colour bars (MJPEG frames fell from about 195 KB to 36 KB), and restoring 0 returned the picture. Idle, every read gives 0xFFFF: the sensor is powered only while its camera streams | measured, 2026-12-09 |
| The bridge's exposure path writes 0x3012 (integration lines), 0x3060 (analog gain) and 0x305E (global gain) through the same I2C routine; its exposure in microseconds is kept in RAM at 0x00B3 | decoded; the RAM value measured following the control, 2026-12-09 |
| Trigger mode (`backlight_compensation=2`) is plain AR0234 slave triggering: 0x301A goes from 0x205C to 0x2958, which clears `stream` and sets `GPI_EN` and `forced_pll_on`. 0x30CE stays 0. Nothing else in 0x3000-0x31FF or 0x3E00-0x3EFF changes but the live status words | measured on both cameras, 2026-12-09 |
| The sensor's frame counter 0x303A counts triggered exposures: from 0xFFFF it follows the strobes exactly (left at strobes - 1, right a constant three above it, exposures made at stream start). It counts the frames of one unbroken frame-timing sequence: a trigger more than about 0.1 ms off the sensor's frame time restarts it (the row below), so a new stream's anchors and a mark alike begin a fresh count. It is 16 bits, wrapping every 546 s at 120 Hz, so the check reads it every 5 s: over 10 minutes it agreed with the strobes to one exposure | measured, 2026-12-09; explained |
| The count belongs to the sensor's own frame timing, not the bridge. In trigger mode the AR0234 keeps counting only while each trigger arrives within about 0.1 ms of its frame time (frame length 0x300A x line length 0x300C at about 55.6 MHz: 757 x 612 = 8.33 ms at 120 fps, 816 at 90, 1224 at 60, as the bridge sets them from the UVC rate). Regular triggers 0.9 to 1.7 ms early or late restart it every frame (120 fps at 9, 10 and 33 ms; 90 fps at 10 and 12 ms; 60 fps at 16 ms); 0.11 ms early (90 fps, 11 ms) counts in runs of about ten. Line length written directly to 680, behind the bridge, made a 9.253 ms trigger count without a break and the 8.328 ms one reset every frame. A late trigger restarts it when the frame time runs out, 8 to 11 ms after the last strobe, before the late trigger itself (33 ms marks) | measured, 2026-12-10; explained |
| So a mark restarts both counts, whatever its length: 78 marks of 78 on each sensor at 12.5 and 33 ms, with continuous reads (an earlier sweep of three marks a length suggested gaps of 21 to 33 ms sometimes did not; retracted). Counted from two strobes before the long interval, every read after a mark shares the delay band of a fresh stream (13.3 to 21.3 ms; 14.2 to 19.8 ms over the 600 s runs). Five marks changed none of the 25 matched registers. No frame was lost and no pair mismatched over 57 marks in three 60 s runs and three drops | measured, 2026-12-10 |
| The counter check's power after a restart, measured by replaying saved runs with one exposure taken off every read of one segment: with a burst of 20 reads at 50 ms after each mark, 35 of 40 segments caught (marks every 3 s) and 3 of 4 (one drop); over a long segment, every injection was caught. The delay band (7.3 to 7.9 ms wide) is nearly a period, so a short segment is caught only when one of its reads falls near the band's edge. A missed exposure is caught regardless by frame identity: its strobe has no frame, counted as lost | measured, 2026-12-10 |
| About 1 read in 2 900 through the bridge returns 0 where the counts read before and after it continue unbroken (7 in 20 594 reads over 10 minutes, both sensors, 0.5 to 1.1 s after any mark): the I2C result never reached the bridge's RAM, not a reset. A classifier that catches 4 of 4 planted misreads and 4 of 4 planted restarts found these and no restart without a mark. `Sensor.read` now reads a 0 a second time; a register that is really 0 survives it. With it, 0 of 20 554 reads over a further 10 minutes and 400 marks were unexplained. This is the likely cause of the one read in about 45 clean runs that fell outside the shared delay | measured, 2026-12-10; fixed |
| A sensor register read takes about 22 ms (four control transfers and an I2C transaction). One inside the capture loop stalls it past four buffers at 120 fps, and the driver drops frames (14 to 49 sequence gaps in 5 s); frames plus gaps still equalled the strobes. Read registers outside the capture loop | measured, 2026-12-09 |
| Replacing the bridge firmware is not needed for any of this, and stays off the table: every sensor register is reachable at run time through the vendor's own interface, while a failed flash write would leave an irreplaceable camera in a recovery mode (1bcf:0b09) that fwupd does not support | decision, 2026-12-09 |
