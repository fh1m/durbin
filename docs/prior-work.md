# The prototype, and what to take from it

Before this repository there was a first Durbin (`durbin-prototype`, private): about 700 kB
of Python, a native capture library, the firmware this one starts from, and a Lichtblick
front end. It was built fast and its ledger records many measurements that were never
independently checked. It is kept whole as a reference. Nothing is copied from it without
being re-measured, and what has been re-measured is in [`findings.md`](findings.md).

| there | what it does | here |
|---|---|---|
| `firmware/durbin_firmware.ino` | trigger (RMT), edge capture (MCPWM), BNO08x over I2C, CRC lines, STREAM with a keep-alive lease, TRAIN/SCAN/RUN patterns | **taken as the baseline**; trigger and capture re-measured |
| `durbin/device.py` (1 621 lines) | controller client, camera set-up, and three ways to bind USB frames to triggers: guarded trains with slow anchor pulses, scan blocks, streaming slots with re-anchoring | read by outline only. The anchor-pulse idea is the one to keep; rebuild it against an optical time code |
| `native/capture.cpp` | V4L2 capture with UVC metadata | not taken yet |
| `durbin/imu.py`, `inertial.py`, `gyro.py`, `imu_noise.py` | sample handling, bias, Allan statistics | not taken; the unit must report reliably first |
| `checkerboard.py`, `aprilgrid.py`, `calibration*.py`, `stereo_recovery.py` | board calibration and an online rotation-only repair | not taken. No calibration of that rig ever met its own limits |
| `depth.py`, `neural_stereo.py`, `trt_stereo.py` | SGM on CPU and CUDA, a TensorRT model | not taken; needs calibration first, and the vehicle has no CUDA |
| `odometry.py`, `openvins.py`, `spatial.py`, `occupancy.py` | sparse stereo odometry, an OpenVINS bridge, maps | not taken; replay-only there |
| `viewer.py`, `lichtblick_assets/`, `ros.py` | the operator front end and ROS 2 bridge | not taken yet |

Its environment was Python 3.14, NumPy 2 and OpenCV 5 with CUDA. This repository's core
stays on the standard library and `pyserial`, so it runs on the vehicle computer.
