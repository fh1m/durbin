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

## What we do not know yet, and how we will find out

- Basalt's and OpenVINS's CPU cost on a Cortex-A76 at our rates. Nobody has published it.
  Both run on a recorded Durbin bag, the same one, on Kutum.
- Whether any feature network compiles for the Hailo-8 and is worth the time it takes from
  the detector. Until one is measured, the CPU paths stand.
- Whether a raw IMU clocked by our controller beats the BNO08x enough to justify the board.
  The Allan deviation and the sample-time scatter decide.
- What the pool gives us to track. Tiles are texture, blank water is not, and turbidity
  changes both. The tracking A/B runs on pool footage, never on a public dataset alone.
