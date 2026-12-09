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

Built and measured offline (Durbin PR 10). Still to build:

1. **Raw V4L2 capture** (`durbin/capture.py`, stdlib `ioctl` and `mmap`, no OpenCV): the video
   node and its metadata node per camera, each buffer paired by V4L2 sequence number with
   its PTS. OpenCV hides both, which is why it cannot be the capture path.
2. **Live sync**: strobe edges from `durbin.link`, frames from the capture, `FrameClock` per
   camera, `pair()` per exposure. A frame with no strobe, a pair with one side missing, or
   a camera clock that leaves its line is reported and never published.
3. **Lock at any time, not only at stream start.** Today the lock needs the stream's two
   anchor gaps. A firmware `MARK` command puts one longer period into a running stream, so
   a host that restarts mid-stream locks again without stopping the cameras.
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
4. Dense depth is a second witness, not the first: OpenCV SGBM at reduced resolution on the
   Pi; StereoNet on the Hailo is reported near 10 fps by its users (lead); the
   FoundationStereo family is the accuracy reference offline, too heavy for the vehicle.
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

**Bar:** a known motion in the pool (a taped run) estimated with and without the stereo
measurement; the error must fall, and the filter's NEES must stay consistent.

## Phase 5. Owning the camera

The DECXIN's UVC bridge accepts the exposure word and the trigger mode; the AR0234 under it
applies a double-buffered register two frames later (onsemi AND9812: frame N+2), which is
the two-frame shift seen between strobe width and picture brightness. Still to learn: the
bridge's firmware, whether it can pass the sensor's embedded data rows (frame counter and
register values in the image), and whether the 1 276 us trigger-to-exposure delay is the
sensor's or the bridge's. A camera module whose firmware we write is the end state if the
bridge stands in the way.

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
