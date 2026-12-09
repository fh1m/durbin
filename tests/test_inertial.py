from durbin.inertial import Inertial
from durbin.protocol import Record


def imu(name, at, sequence, message=0):
    return Record(1, message, 'IMU', (name, str(at), str(sequence), '3', '0', '0', '9.8'))


def test_a_clean_stream_has_no_break_and_its_rate():
    i = Inertial()
    for k in range(400):
        i.record(imu('GYRO', 1_000_000 + 2500 * k, k % 256))
    g = i.channels['GYRO']
    assert (g.samples, g.breaks, g.backwards, g.longest_gap_us) == (400, 0, 0, 2500)
    assert abs(g.rate_hz - 400.0) < 1e-6


def test_a_lost_sample_is_counted_by_the_sensors_own_counter_across_the_wrap():
    i = Inertial()
    for k in [253, 254, 255, 1, 2, 3]:          # 0 missing, across the 8-bit wrap
        i.record(imu('ACCEL', 1000 * (k if k > 100 else k + 256), k))
    a = i.channels['ACCEL']
    assert a.breaks == 1 and a.longest_gap_us == 2000


def test_a_time_that_goes_back_is_counted_and_other_records_ignored():
    i = Inertial()
    i.record(imu('GYRO', 5000, 1))
    i.record(imu('GYRO', 4000, 2))
    i.record(Record(1, 3, 'EDGE', ('L', '1', '7000')))
    assert i.channels['GYRO'].backwards == 1 and list(i.channels) == ['GYRO']
