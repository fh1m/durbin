# Durbin: from a synced pair to depth the vehicle can trust

Durbin's job is the one a ZED or a RealSense does, built in the open and owned end to end:
two global-shutter cameras and an inertial unit on one clock, calibrated once, and from
them the distance to every detection, with its uncertainty, and the motion of the
vehicle. Every phase below ends in a check that can fail. A number is measured here,
cited, or marked as a lead.

## What a commercial camera does, and what we do instead

| what | ZED, RealSense, OAK-D | Durbin |
|---|---|---|
| Both sensors expose together | hardware sync line between the two sensors (OAK-D: FSIN, below 10 us) | the controller triggers both; right minus left strobe 0 to 1 us (measured, findings.md) |
| Which exposure a frame is | frame counter and timestamp in the frame metadata | the camera's 48 MHz PTS in the UVC payload header, fitted to the controller's strobe edges: frame k is strobe k, worst residual 0.5 us at 120 Hz (measured, `durbin.sync`) |
| Inertial unit on the same clock | the camera's own IMU, timestamped by its ASIC | the BNO08x stamped by the controller's interrupt capture (measured: 10 min, no lost sample) |
| Calibration | factory, at full resolution, stored on the device (ZED SN file; OAK EEPROM, factory and user sets apart) | one rig calibration in air, stored on the controller with the cameras' identity, read at every connect |
| Calibration over its life | RealSense on-chip self-calibration with a health number, and tare to a known distance; ZED `updateSelfCalibration`; both say a recalibration is for a changed optical path such as a housing or water | a live health number from vertical disparity of matched features; online correction of the small rotation only; tare in the pool against the tile grid, whose size is known |
| Underwater | none; ZED staff point to manual recalibration underwater | refraction modelled, not calibrated away: Pinax (calibrate once in air, water by its index, salinity included), port parameters from the open refractive calibration toolbox, the index estimated online if needed |

Sources are listed at the end.

## Phase 1. Every frame named in hardware, live (the do-or-die part)

Built and measured offline (Durbin PR 10); items 1, 2 and 4 now run live, checked by
`tools/sync_check.py` on both cameras and the inertial unit together (findings.md, *Starving
the host*), including a camera forced off the bus and back. `durbin.rig` is the device a
consumer runs: pairs of one exposure with both pictures and inertial samples that never go
back in time, on the controller clock, with every recovery inside it; the check runs on it.
Each sensor's own frame counter is a second, independent witness: every read of it, on both
cameras, under load and after a drop, is explained by one delay from strobe to count, with
one exception in about 45 clean runs still open (findings.md, *Not known*). Item 3 runs on the
bench (firmware 1.8.0): a camera back on the bus relocks on a mark with the other camera losing
no frame. Still to build: the ROS node in Mongla that publishes the rig (bead m0e).

1. **Raw V4L2 capture** (`durbin/capture.py`, stdlib `ioctl` and `mmap`, no OpenCV): the video
   node and its metadata node per camera, each buffer paired by V4L2 sequence number with
   its PTS. OpenCV hides both, which is why it cannot be the capture path.
2. **Live sync**: strobe edges from `durbin.link`, frames from the capture, `FrameClock` per
   camera, `pair()` per exposure. A frame with no strobe, a pair with one side missing, or
   a camera clock that leaves its line is reported and never published.
3. **Lock at any time, not only at stream start.** Today the lock needs the stream's two
   anchor gaps. A firmware `MARK` command puts one longer period into a running stream, so
   a host that restarts mid-stream locks again without stopping the cameras. The mark is
   1.5 periods, 4 ms from one period and from two, so no lost frame can look like it. It
   restarts both sensors' frame counters, as any trigger off the sensor's frame time does (the
   AR0234's own timing), and nothing else: the counter check counts from it. The trigger
   period must stay within about 0.1 ms of the frame time the UVC rate sets: the check asks
   the rate from the period and refuses a sensor whose frame time (0x300A x 0x300C) is more
   than 50 us off it, and the Mongla node must do the same (`bridge.frame_time_matches`).
4. **Trigger mode is set and checked by the capture**, never assumed: `backlight_compensation=2`,
   manual exposure, the exposure word written after the stream starts. A camera that
   free-runs shows as strobes at its own 8.33 ms with the trigger elsewhere: refused.

**Bar:** ten minutes at 120 Hz with the lock, both cameras: every frame placed on its strobe
within 5 us, every lost frame named by its strobe, zero pairs of different exposures; and a
forced USB drop of one camera mid-run shows its lost frames and no wrong pair. Injection:
delete one frame from a recording and the check must name it.

## Phase 2. Calibrated once, carried for life

1. **The rig is rigid first.** The cameras and the inertial unit on one machined bracket;
   a calibration is only as permanent as the mount. Temperature moves intrinsics and the
   baseline (stereo camera patents); log the controller's temperature with every frame.
2. **Factory calibration in air**, full resolution, ChArUco board, intrinsics, stereo
   extrinsics and camera-to-IMU extrinsics (Kalibr's camera-IMU tool). The time offset is
   not estimated: it is measured in hardware; Kalibr's estimate must agree with zero within
   its uncertainty, which is a check of the whole timing chain.
3. **Stored on Durbin**, not on a laptop: the controller's flash keeps the calibration, its
   date, the rig identity and a checksum, and answers `CALIB` at connect. Both DECXIN
   cameras report the same serial (`01.00.00`), so the rig is identified by the controller
   and the USB port, and a swapped cable is caught by the stereo health number below.
4. **Water by model.** Flat-port refraction by the Pinax model from the in-air calibration;
   the port's distance and normal from the open refractive calibration toolbox. The pool's
   index is known; salinity changes it, so the index is a parameter, and online estimation
   (Singh et al.) is the fallback.
5. **Health and tare, never a full recalibration in the field.** A health number every
   second: median vertical disparity of matched features after rectification. Above its
   bar, the small relative rotation is re-estimated online (rectifying-homography method)
   and logged. Tare: the pool's tiles are a target of known size at a known depth below the
   barometer; the depth error at that distance is corrected and recorded, as RealSense tare
   does against ground truth.

**Bar:** in air, a board at 0.5, 1, 2 and 3 m measured by tape: depth error inside the
Z²·σd/(f·B) envelope with σd from the measured matching noise. In the pool, the tile grid
at a barometer-measured depth reads its known spacing within the same envelope, before and
after a day of handling, without a recalibration.

## Phase 3. How far is that detection, robustly

1. Detect on the left frame on the Hailo, as the vehicle does now.
2. For each box, search the right rectified frame along the epipolar band only (the AMZ
   Driverless method): matched features inside the box, disparity the median, its spread
   the measurement noise. No dense map is needed for a distance.
3. Report distance with its standard deviation from the disparity spread and Z²·σd/(f·B);
   refuse a box with too few matches, a disparity below the bar, or a health number out of
   bounds. A refusal says which.
4. Dense depth is the second layer (decision 3 below), measured, not assumed: OpenCV SGBM at
   reduced resolution on the Pi against StereoNet on the Hailo, which its users report near
   10 fps (lead). The FoundationStereo family is the accuracy reference offline; its
   distilled real-time variant is a candidate to compile for the Hailo.
   Underwater stereo networks (UWStereo, StereoAdapter-2) are trained on synthetic water:
   leads to test on our footage, not to ship on trust.

**Bar:** props at taped distances in the pool, 1 to 4 m: every reported distance within its
own 2σ, refusals counted, no distance reported for a box on a featureless prop.

## Phase 4. Durbin's motion, into Mongla's filter (bead m0e)

Stereo-inertial odometry from the synced pair and the inertial unit: Basalt and OpenVINS
are the two to measure (OpenVINS calibrates extrinsics and time offset online; Basalt is
the faster on embedded CPUs). Either one's output becomes a measurement with covariance
into `mongla_localization`, never a second estimator (owner decision). SVIn2 and MINS show
the same shape underwater and multi-sensor.

The inertial samples are integrated by their own timestamps, never by an assumed rate: the
BNO08x's fused reports are unevenly spaced (gaps to 11.8 ms at a 3.9 ms accelerometer period,
consecutive sequence numbers either side), and its raw reports by 7.1 to 12.4 ms at 7.8 ms
(findings.md). A preintegrator that counts samples, or a driver that resamples onto a fixed
grid, puts those gaps into the motion.

**Bar:** a known motion in the pool (a taped run) estimated with and without the stereo
measurement; the error must fall, and the filter's NEES must stay consistent.

## Phase 5. Owning the camera

The DECXIN's UVC bridge accepts the exposure word and the trigger mode; the AR0234 under it
applies a double-buffered register two frames later (onsemi AND9812: frame N+2), which is
the two-frame shift seen between strobe width and picture brightness. The bridge's firmware
is now read (findings, *The camera bridge*): its own vendor selectors read and write every
sensor register at run time, volatile, with no flash write, so the sensor is ours without
replacing the firmware. The cameras cannot be bought again, so the firmware is not
rewritten. Still to learn: whether the bridge passes the sensor's embedded rows into the
stream, and whether the
1 276 us trigger-to-exposure delay is the sensor's or the bridge's (now readable in its
registers).

## The whole chain: what we own, what we could, what to change

Durbin is a chain: photons, sensor, camera bridge, USB, kernel, capture, sync,
calibration, matching, detection, distance, motion. For each link, who owns it today,
and what owning it would give.

| link | today | owned? | change, and why |
|---|---|---|---|
| exposure timing | our controller triggers, strobes timestamped on its clock | **yes** | keep. Measured: 0 to 1 us between left and right, every frame named |
| sensor (AR0234) | every register, read and written at run time through the bridge's vendor selectors (`durbin/bridge.py`) | **yes** | set both sensors identically from our side: integration lines (0x3012), gains (0x305E, 0x3060), window, trigger mode. Read the sensor's temperature beside each calibration. The cameras stay; no new module |
| compression | MJPEG inside the bridge | no | MJPEG's 8x8 blocks put false edges where stereo matches. Raw over CSI removes them, and the Pi 5's hardware ISP debayers without CPU. Until then, measure the MJPEG decode cost of two 120 fps streams on the Pi; it is likely a whole core |
| transport | USB 2, per-frame arrival jitter about half a period | partly | the camera PTS makes the jitter harmless for timing. CSI removes USB entirely |
| inertial unit | BNO08x on I2C, its fusion closed | partly | use its raw gyro and accelerometer only (IMURAW), never its fusion. Then a raw IMU we read over SPI into our own FIFO and timestamps (bead omv) |
| controller clock to Pi clock | not mapped | **can** | a lower-envelope fit of record arrival against controller time. That puts Durbin on the clock Mongla's topics use, to well under a millisecond; it has to be measured |
| calibration | none stored yet | **can** | phase 2: once in air, stored on the controller, water by model, health always on |
| matching | none yet | **can** | sparse and per detection on the CPU; dense only as a second witness |
| detection | Hailo-8, left camera, Mongla's models | the weights, yes; the compiler (Hailo DFC), no | accept the compiler; own everything around it |
| motion (VIO) | none yet | **can** | Basalt or OpenVINS, both open, measured on the Pi before choosing |

## Design decisions

1. **One process from capture to answer.** Two 720p streams at 120 Hz are about 220 MB/s
   of decoded pixels. They never cross ROS. The process that captures, syncs, matches and
   measures publishes only distances with their sigma, the motion, and a rate-limited
   debug picture. This is Mongla's mailbox lesson (16.9 ms against 396 ms stale), applied
   one step earlier.
2. **Rates are split by job, not set by the camera.**
   - Capture and sync: 120 Hz.
   - VIO: grey, half resolution, 30 to 60 Hz.
   - Detection on the Hailo: left only, at the rate its budget leaves.
   - Matching: only where a detection is, at that detection's rate.

   The Hailo measured 99 Hz alone on Mongla's model, so two cameras at 120 Hz each were
   never possible. Nothing above asks for it.
3. **Depth everywhere, in three layers, each within its own budget.** Mongla must know how
   far anything it sees is: a detection, a point it picks, or the scene around it.
   - *On demand, any pixel or box, every frame.* Rectify only the rows asked about and
     match along the epipolar band (census, then sub-pixel). A box costs a few thousand
     pixels, so there is no limit on how many are asked for. This answers detections and
     any point a mission names.
   - *Dense, at a lower rate.* A full disparity map, on whichever engine measures best on
     the Pi: SGBM on the CPU at reduced resolution, or a stereo network on the Hailo
     time-shared with the detector. The detector keeps its rate first; dense depth takes
     what is left. Both are measured on our own frames before one is chosen.
   - *Remembered.* Every dense map is placed by Durbin's own motion into a local 3D map
     around the vehicle. A surface seen once has a distance even when the current frame
     cannot match it: blank water, glare, or out of view. This is what lets Mongla
     "see everything", not just the current frame.
   - *Refraction-aware rectification, so all three work underwater.* The flat port is
     modelled (Pinax) and folded into the rectification maps. The matchers then see the
     geometry they expect, at no extra cost per frame.

4. **Two independent distances for every known prop.** Stereo gives one. The box height
   against the prop's known size, through the calibrated focal length, gives the other.
   - When they agree, the distance is trusted.
   - When they disagree, the vehicle is told which, and why.

   This is CLAUDE.md's rule that only a second, independent observation checks a number.
5. **Every detection is also a free calibration check.** Each sighting of a prop of known
   size tests the stereo scale: the baseline and the water model together. Over a run
   that becomes a continuous tare without a target board. A drift beyond its bar is
   flagged, and its cause is named: scale (water or baseline) or rotation (vertical
   disparity).
6. **Calibrate once; the rig, not the software, keeps it.**
   - One machined bracket for both cameras and the IMU.
   - Fixed focus, glued.
   - Temperature logged.

   Software corrects only what it can observe: the small relative rotation, and scale
   against known props. Anything larger is a FAIL at bringup, not a silent re-fit.
7. **Detection quality at range comes from resolution where it matters.** The detector
   sees the full frame at 640. A far, small target is re-detected on a crop of the full
   1280 x 720 picture around its last box, so it gets twice the pixels at no extra Hailo
   time per frame. The scorer is written first: recall against distance on Mongla's
   archive footage, with and without the crop.

## What not to build

- Image preprocessing. It was measured in 17 configurations and never helped.
- ROS image transport at the capture rate.
- The BNO08x's own fusion as an input.
- A second estimator. Durbin's motion is a measurement into `mongla_localization`.

## In order

Each layer's choice between open code and our own, and the measurement that settles it, is
in [`stack.md`](stack.md).


1. Land live sync and the stereo pairer (this branch). Then measure on the Pi: the CPU cost
   of decoding both MJPEG streams, and the controller-to-Pi clock fit.
2. Phase 2 calibration with the health number, and the rigid bracket.
3. Depth on demand for any box or pixel, with the known-size cross-check (decisions 3
   and 4) and its pool bar. Then dense depth: SGBM against a Hailo stereo network on our
   frames, then the local 3D map.
4. A CSI AR0234 pair on the bench: raw, embedded rows, sensor trigger. Compare it against
   the DECXIN pair on matching noise and CPU before switching.
5. VIO on the Pi (Basalt against OpenVINS, measured), then into `mongla_localization` (m0e).

## Sources

- Stereolabs: [camera calibration](https://www.stereolabs.com/docs/video/camera-calibration/), [recalibration](https://support.stereolabs.com/hc/en-us/articles/360011828773-Can-I-recalibrate-my-ZED-camera-), [self-calibration issues](https://community.stereolabs.com/t/self-calibration-issues-on-zed-2i/10932)
- RealSense: [self-calibration for D400](https://dev.intelrealsense.com/docs/self-calibration-for-depth-cameras), [best known methods over lifetime](https://www.intelrealsense.com/best-known-methods-for-optimal-camera-performance-over-lifetime)
- Luxonis: [stereo recalibration](https://docs.luxonis.com/hardware/platform/calibration), [hardware sync FSYNC](https://docs.luxonis.com/hardware/platform/deploy/data-sync/hardware-sync), [AR0234 sync thread](https://discuss.luxonis.com/d/2303-please-share-the-status-of-hw-sync-for-oak-ffc-4p-ar0234-based-stereo-pair/13)
- VersaVIS, open camera-IMU sync board: [paper](https://arxiv.org/abs/1912.02469), [code](https://github.com/ethz-asl/versavis)
- Linux UVC metadata: [V4L2_META_FMT_UVC](https://docs.kernel.org/6.8/userspace-api/media/v4l/pixfmt-meta-uvc.html)
- AR0234: [datasheet](https://www.onsemi.com/products/sensors/image-sensors/ar0234at), AND9812 (register update in frame N+2)
- Refraction: [Pinax code](https://robotics.constructor.university/code-data/code-pinax/), [refractive calibration toolbox](https://arxiv.org/abs/2405.18018), [online refractive index in VIO](https://arxiv.org/html/2409.12074v1), [self-calibrating refractive model](https://arxiv.org/pdf/2310.16658v1)
- Online stereo self-calibration: [rectifying homography](https://arxiv.org/abs/2309.10314v4), [markerless extrinsic with covariance](https://arxiv.org/pdf/1903.10705)
- Camera-IMU: [Kalibr camera-IMU](https://github.com/ethz-asl/kalibr/wiki/camera-IMU-calibration), [OpenVINS calibration](https://docs.ros.org/en/api/ov_core/html/gs-calibration.html), [MINS](https://github.com/rpng/MINS), [SVIn2](https://www.cs.dartmouth.edu/~rlab/publications/rahman2022svin2.pdf), [HybVIO comparison incl. Basalt](https://arxiv.org/pdf/2106.11857)
- Depth from detections: [AMZ Driverless](https://arxiv.org/pdf/1905.05150), [object depth and size by stereo](https://arxiv.org/html/2409.07623v1)
- Stereo matching: [Fast-FoundationStereo](https://arxiv.org/html/2512.11130v1), [UWStereo](https://arxiv.org/abs/2409.01782), [StereoAdapter-2](https://arxiv.org/html/2602.16915), [embedded SGM on ARM](https://mdpi.com/1424-8220/21/11/3938), [Hailo stereo thread](https://community.hailo.ai/t/stereo-depth-with-raspberry-pi/13820)
- RoboSub teams using ZED depth: [NYU 2025](https://robonation.org/app/uploads/sites/4/2025/07/RS25_TDR_New-York-University-AUViolets.pdf), [Troy 2025](https://robonation.org/app/uploads/sites/4/2025/07/RS25_TDR_Troy-High-School-SPEAR.pdf), [Bumblebee 2026](https://robonation.org/app/uploads/sites/4/2026/07/RS26_TDR_NationalUnivofSingapore_Bumblebee.pdf)
