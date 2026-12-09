# The software stack, layer by layer

Durbin's timing layer is ours and measured (findings.md). This page covers every layer above
it: what open work exists, what we would build ourselves, and the measurement that decides
between them on the vehicle computer, a Raspberry Pi 5 with a Hailo-8. Read 2026-12-10.
Where no one has published a number on this hardware, the row says so. Then the choice is
an A/B on our own frames, not a citation.

The rule for every row: **open code is taken only where it beats what we can own, on our
frames, by a bar written first.** We own the chain from firmware to thruster. Where we take
someone else's code, it sits behind one interface we can replace.

| layer | open option | in-house option | evidence so far | decides it |
|---|---|---|---|---|
| exposure timing | none matches it | **ours, done**: controller trigger, strobe capture, PTS fit, 0.5 us | findings.md | done |
| inertial sensor | BNO08x raw reports (now) | a raw IMU on SPI whose sample clock the controller drives, so every sample is on the controller's clock by construction | ICM-42688-P and ICM-45686 both take an external clock; ICM-42688-P gyro noise 2.8 mdps/sqrt(Hz), ICM-45686 2.5 ([TDK](https://invensense.tdk.com/wp-content/uploads/2024/12/tdk-invensense-flyers_smartmotion.pdf), [ICM-45686](https://www.invensense.tdk.com/en-us/products/6-axis/icm-45686)); the BNO08x's raw stream has gaps to 12.4 ms and one late stamp in about 112 runs | Allan deviation over 2 h, both parts on the bench; sample times against the controller clock |
| calibration | Kalibr (target, camera-IMU, rolling shutter by Huai et al.) | none; calibration is a solved problem with a target | [iKalibr](https://arxiv.org/abs/2407.11420) is targetless; with a target and a rig we can move by hand, targetless buys nothing here | Kalibr's time offset must come out zero within its sigma: that checks the timing chain |
| water model | Pinax, refractive toolbox | the flat-port model folded into rectification (plan, Phase 2) | plan.md sources | the tile grid at a barometer depth, as plan.md Phase 2 |
| features and matching | XFeat (CPU, 2024); SuperPoint + LightGlue | KLT patch flow, as Mongla's downward camera and Basalt's front end already use | XFeat runs real time on a laptop CPU, with an ARM figure in its supplement; LightGlue costs about 10x XFeat on a CPU ([slate tiles, i7](https://arxiv.org/pdf/2607.04811)); no Hailo-8 compile of SuperPoint or LightGlue is published ([Hailo forum](https://community.hailo.ai/t/deploying-superpoint-lightglue-on-hailo-8-raspberry-pi-ai-hat-best-workflow/19557)) | on our pool footage: tracks kept per second through turns and over blank water, and CPU per frame on the Pi |
| visual-inertial odometry | Basalt; OpenVINS; ORB-SLAM3 | none at first: VIO is years of work, and the open ones are good | ORB-SLAM3 most accurate, OpenVINS lightest, outdoors ([JFR 2025](https://onlinelibrary.wiley.com/doi/10.1002/rob.22581)); no Basalt figure on ARM; Basalt's front end on a Vulkan GPU ([VkVIO](https://arxiv.org/pdf/2609.30459)), and the Pi 5's GPU speaks Vulkan; a VINS-Mono variant at 50 fps on a CM4 ([LEVIO](https://arxiv.org/pdf/2602.03294)) | Basalt against OpenVINS on the Pi, on the same recorded run: CPU, drift over a taped pool run, NEES. Plan, Phase 4 |
| underwater VIO | SVIn2, AQUA-SLAM, GeVI-SLAM | Mongla's own filter, fed Durbin's motion as one measurement | most add a DVL or sonar we do not have ([AQUA-SLAM](https://arxiv.org/abs/2510.21215), [GeVI-SLAM](https://arxiv.org/pdf/2510.24533)); gravity alignment (GeVI) and pressure depth carry over | a lead only: our vehicle has neither DVL nor sonar |
| fusion | GTSAM, a second estimator | **ours**: `mongla_localization`'s right-invariant EKF, Durbin's motion and distances as measurements with covariance | owner decision: no second estimator | plan, Phase 4 bar |
| distance to a detection | dense networks | **ours**: epipolar search inside the box, median disparity, sigma from its spread, plus the known-size distance as a second witness | plan, Phase 3 and decisions 3-4 | props at taped distances, every reported distance within its own 2 sigma |
| dense depth | StereoNet on the Hailo (about 10.8 fps at 368 x 1232 in the [model zoo](https://github.com/hailo-ai/hailo_model_zoo/blob/master/docs/public_models/HAILO8/HAILO8_stereo_depth_estimation.rst), slower on a Pi's single PCIe lane, [forum](https://community.hailo.ai/t/official-fps-benchmark-on-hailo-8-using-raspberry-pi-5/18873)); LightStereo-class 2D networks, unproven on Hailo | OpenCV SGBM at reduced resolution on the CPU | no int8 NPU number for any lightweight stereo network ([LightStereo](https://arxiv.org/pdf/2406.19833v3)) | on our frames: fill rate, error against taped distances, and the Hailo time it takes from the detector |
| detection | newer YOLOs; RF-DETR (no Hailo figure found) | **ours**: Mongla's yolov8n on the Hailo, measured 3.3x yolo11n's rate at equal INT8 accuracy (Mongla measured-bars 98) | a vendor-competitor benchmark puts YOLO26n at 15 fps end to end on a Pi 5 + Hailo-8 ([Sixfab](https://sixfab.com/blog/raspberry-pi-5-ai-hat-benchmark-deepx-vs-hailo/)) | Mongla's own model pipeline; unchanged |

## Decided with the owner, 2026-12-10

- **Order**: calibration, then the distance to each detection (Phase 3). Motion (VIO) after.
  **No dense depth** until a mission needs it.
- **Open code first.** Each layer takes the best-evidenced open option (papers, current
  repositories, how the community solved it) behind one interface, and we write our own only
  where nothing open meets the bar.
- **Calibration: Kalibr**, offline on the dev box, for the stereo pair now and camera-IMU
  later, against an **AprilGrid** (`tools/aprilgrid.py`, checked by decoding all 35 tags in
  Kalibr's order). Kalibr gave the best estimates of six target-based tools in a
  [2024 review](https://www.mdpi.com/1424-8220/24/20/6595); the AprilGrid is its native target
  and serves the camera-IMU calibration too ([target guide](https://calib.tools/guides/charuco-vs-checkerboard-vs-aprilgrid/)).
  Still to check: Kalibr's own detector on a photograph of the print.
- **The rig**: a rigid bracket, baseline 100 mm (owner). About 3.3 cm of error at 4 m for
  0.25 px of matching noise, in water.
- **Water**: Mongla's flat-port `RefractiveRectifier` (Pinax), validated by the board in water.
- **Distance in a box**: census matching along the epipolar band inside the box, a forward
  and backward check, samples kept within 3 MAD of the median, sigma from their spread
  ([object-centric census ranging](https://arxiv.org/html/2604.07980), [MAD filter](https://arxiv.org/pdf/2605.08213)),
  and the known-size distance as the second witness.
- **Inertial: the BNO08x's raw reports for everything now** (owner). The MPU-6050 is measured
  against it (2 h Allan deviation, sample-time scatter) only if the BNO08x fails a bar.

- **On the vehicle**: Durbin stays a plain library; its node lives in Mongla's
  `mongla_vision` as the forward camera source, so detection gets frame identity with
  no second capture of the same camera (owner, 2026-12-10).
- **Exposure and gain are ours, matched**: the host sets one exposure (the strobe width)
  and the same gain registers on both sensors, volatile only, logged per frame (owner,
  2026-12-10).
- Durbin waits while Mongla is readied for the water test (owner, 2026-12-10).

## Calibration as a product: calibrated once, checked always

A ZED or a RealSense is calibrated in the factory and then looks after itself. Durbin must
too: a recalibration on the competition ground costs a run, and a calibration that goes bad
mid-run without saying so is worse. What they do, and what Durbin does:

1. **Calibrated once, stored on the device.** Kalibr in air with the AprilGrid; the result,
   its date, the rig and a checksum live in the controller's flash and are read at connect
   (plan, Phase 2). Nothing on the vehicle computer can drift from it.
2. **A health number, always, from any scene.** RealSense's on-chip health check needs no
   target and returns a signed, normalised calibration error, acceptable under 0.25
   ([white paper](https://dev.realsenseai.com/docs/self-calibration-for-depth-cameras)).
   Durbin's is the median vertical disparity of matched features after rectification, every
   second, with a confirmation step so a small drift is not missed and a bad frame is not
   believed ([Moravec and Sara 2024](https://link.springer.com/article/10.1007/s10044-024-01264-1)).
   It is published beside every distance.
3. **Correct only what can be observed, online.** A small relative rotation shows as vertical
   disparity and is re-estimated through the rectifying homographies, from vertical residuals
   only ([Zhao et al.](https://arxiv.org/abs/2309.10314v4)), with its uncertainty
   ([Lee 2025](https://mdpi.com/1424-8220/25/8/2565)). Scale (baseline and water together) is
   not observable that way; it is checked by every sighting of a prop of known size and by the
   pool tiles at a barometer depth, RealSense's tare against a known distance
   ([lifetime methods](https://www.intelrealsense.com/best-known-methods-for-optimal-camera-performance-over-lifetime/)).
4. **Every distance carries its own accuracy.** Sigma from the matching spread and
   Z^2 sigma_d / (f B), widened when the health number rises. Mongla never acts on a distance
   whose accuracy is unknown: out of bounds, the distance is refused and says why.
5. **Anything larger is a FAIL at bringup**, never a silent re-fit: a rotation past what the
   online correction is trusted for, a scale disagreement past its bar.

**Bar:** the health number and the online rotation are injection-verified: a rotation of the
right image by a known fraction of a degree must raise the number past its bar and be
recovered within its uncertainty; a scale error injected into the baseline must be caught by
known-size props. Then in the pool, before and after a day of handling, no recalibration.

## What we do not know yet, and how we will find out

- Basalt's and OpenVINS's CPU cost on a Cortex-A76 at our rates. Nobody has published it.
  Both run on a recorded Durbin bag, the same one, on Kutum.
- Whether any feature network compiles for the Hailo-8 and is worth the time it takes from
  the detector. Until one is measured, the CPU paths stand.
- Whether the BNO08x's raw reports are good enough for camera-IMU calibration and VIO. Its
  Allan deviation decides; the MPU-6050 is measured against it only if not.
- What the pool gives us to track. Tiles are texture, blank water is not, and turbidity
  changes both. The tracking A/B runs on pool footage, never on a public dataset alone.
