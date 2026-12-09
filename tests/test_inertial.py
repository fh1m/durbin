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
    assert i.channels['GYRO'].steps_back == [(5000, 4000, 2)]


def test_controller_times_are_judged_against_the_sensors_own_clock_not_its_count():
    i = Inertial()
    start = sensor = 4_294_000_000                        # the sensor clock wraps inside the run
    for k in range(400):
        sensor += 7100 + (k * 37) % 1500                  # it does not sample on a fixed grid
        controller = 1_000_000 + 0.999889 * (sensor - start)
        late = 180 if k == 200 else 0                     # one transfer stamped 180 us late
        i.record(Record(1, k, 'IMURAW', ('1', 'ACCEL', str(round(controller) + late), str(sensor % 2**32), str(k % 256))))
    rate, worst = i.clocks['ACCEL'].fit()
    assert abs(rate - 0.999889) < 1e-6 and 170 < worst < 185


def test_a_repeated_time_is_told_apart_from_one_going_back():
    i = Inertial()
    for at, k in ((5000, 1), (5000, 2), (4000, 3)):
        i.record(imu('ACCEL', at, k))
    a = i.channels['ACCEL']
    assert (a.repeated, a.backwards, a.worst_back_us) == (1, 1, 1000)


def test_the_raw_reports_name_the_longest_gap_on_the_sensors_own_clock():
    # Measured on Kutum: the fused accelerometer went 11.8 ms between consecutive sequence
    # numbers while its raw reports kept their 7.3 to 8.2 ms spacing straight through: the
    # sensor's own output schedule, not a lost sample. A gap in the raw reports is one.
    from durbin.inertial import SensorClock
    clock = SensorClock()
    t = 0
    for k in range(200):
        t += 30_000 if k == 120 else 7_800
        clock.add(1_000_000 + t, (4_294_000_000 + t) % 2**32)      # across the 32-bit wrap
    assert clock.longest_gap_us() == 30_000
    assert SensorClock().longest_gap_us() is None
