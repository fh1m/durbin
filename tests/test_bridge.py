import ctypes
import struct

import pytest

from durbin import bridge


class FakeBridge:
    """The bridge as its firmware behaves (docs/findings.md): GET sel 5 replies zero and leaves
    the value in RAM 0x00F9 big-endian; GET sel 0x1B sends the long at the pointer low byte first."""

    def __init__(self, registers):
        self.registers, self.ram, self.sent = dict(registers), bytearray(0x200), []
        self.address = self.pointer = 0

    def __call__(self, fd, request, arg):
        unit, selector, code, size, ptr = struct.unpack('<BBBxH2xQ', arg)
        assert request == bridge.UVCIOC_CTRL_QUERY and unit == 4
        self.sent.append((code, selector))
        data = ctypes.string_at(ptr, size)
        if (code, selector) == (bridge.SET_CUR, 4):
            self.address = struct.unpack('<H', data)[0]
        elif (code, selector) == (bridge.GET_CUR, 5):
            self.ram[0xF9:0xFB] = struct.pack('>H', self.registers.get(self.address, 0xFFFF))
            ctypes.memmove(ptr, bytes(size), size)
        elif (code, selector) == (bridge.SET_CUR, 5):
            self.registers[self.address] = struct.unpack('<H', data)[0]
        elif (code, selector) == (bridge.SET_CUR, 0x1A):
            self.pointer = struct.unpack('<I', data)[0]
        elif (code, selector) == (bridge.GET_CUR, 0x1B):
            ctypes.memmove(ptr, bytes(self.ram[self.pointer:self.pointer + 4])[::-1], 4)


def test_read_returns_the_register_the_bridge_left_in_ram():
    fake = FakeBridge({0x3000: 0x0A56, 0x301A: 0x2958})
    sensor = bridge.Sensor('/dev/null', ioctl=fake, fd=-1)
    assert sensor.read(0x3000) == 0x0A56
    assert sensor.read(0x301A) == 0x2958


def test_a_sensor_that_does_not_answer_reads_ffff():
    sensor = bridge.Sensor('/dev/null', ioctl=FakeBridge({}), fd=-1)
    assert sensor.read(0x3000) == 0xFFFF


def test_write_then_read_back():
    fake = FakeBridge({0x3070: 0})
    sensor = bridge.Sensor('/dev/null', ioctl=fake, fd=-1)
    sensor.write(0x3070, 2)
    assert sensor.read(0x3070) == 2


def test_otp_registers_are_refused_and_nothing_is_sent():
    fake = FakeBridge({})
    sensor = bridge.Sensor('/dev/null', ioctl=fake, fd=-1)
    for register in (0x304A, 0x304C, 0x3054):
        with pytest.raises(ValueError):
            sensor.write(register, 1)
    assert fake.sent == []


@pytest.mark.parametrize('code, selector', [(0x01, 0x09), (0x01, 0x0A), (0x01, 0x0C), (0x01, 0x0D),
                                            (0x01, 0x08), (0x01, 0x1B), (0x01, 0x03)])
def test_flash_and_memory_writes_are_never_sent(code, selector):
    with pytest.raises(ValueError):
        bridge.query(-1, code, selector, bytes(4), ioctl=FakeBridge({}))


def test_mismatched_names_only_the_registers_that_differ():
    left = bridge.Sensor('/dev/null', ioctl=FakeBridge({r: 1 for r in bridge.MATCHED}), fd=-1)
    right = bridge.Sensor('/dev/null', ioctl=FakeBridge({**{r: 1 for r in bridge.MATCHED}, 0x3012: 90}), fd=-1)
    assert bridge.mismatched(left, right) == {0x3012: (1, 90)}
    assert bridge.mismatched(left, left) == {}


def test_a_counter_read_bounds_the_delay_from_strobe_to_count():
    strobes = [1000.0 + 8328 * k for k in range(100)]
    # 10 counted (value 9), read by a transfer from 2 ms to 9 ms after strobe 11's rise
    low, high = bridge.count_delays(9, strobes[11] + 2000, strobes[11] + 9000, strobes)
    assert (low, high) == (strobes[11] + 2000 - strobes[10], strobes[11] + 9000 - strobes[9])
    # one exposure missed: the same read admits only delays a whole period longer
    missed = bridge.count_delays(8, strobes[11] + 2000, strobes[11] + 9000, strobes)
    assert missed == (low + 8328, high + 8328)


def test_the_count_is_taken_across_its_16_bit_wrap():
    strobes = [8328.0 * k for k in range(70_000)]          # 583 s: the counter wrapped once
    read = strobes[66_000] + 3000
    low, high = bridge.count_delays((66_000 - 3) % 0x10000, read, read + 7000, strobes)
    assert low <= 2 * 8328 + 3000 <= high                  # it counted up to strobe 65 997


def test_a_read_before_the_first_exposure_bounds_the_delay_from_one_side():
    strobes = [1000.0, 9328.0]
    assert bridge.count_delays(0xFFFF, 1500.0, 1800.0, strobes) == (500.0, float('inf'))


def test_a_transfer_that_fails_to_zero_is_read_again():
    # About 1 in 2 900 reads through the bridge comes back 0 between two counts that continue
    # (findings.md): the I2C result never reached its RAM. A real 0 survives a second read.
    class Flaky(FakeBridge):
        fail = 1
        def __call__(self, fd, request, arg):
            unit, selector, code, size, ptr = struct.unpack('<BBBxH2xQ', arg)
            super().__call__(fd, request, arg)
            if (code, selector) == (bridge.GET_CUR, 5) and self.fail:
                self.fail -= 1
                self.ram[0xF9:0xFB] = bytes(2)

    sensor = bridge.Sensor('/dev/null', ioctl=Flaky({bridge.FRAME_COUNT: 812}), fd=-1)
    assert sensor.read(bridge.FRAME_COUNT) == 812
    zero = bridge.Sensor('/dev/null', ioctl=FakeBridge({0x3070: 0}), fd=-1)
    assert zero.read(0x3070) == 0


def test_a_count_past_every_strobe_admits_no_delay():
    strobes = [1000.0 + 8328 * k for k in range(10)]
    # 15 counted, but only 10 strobes ever rose: no delay explains it (it crashed the check)
    low, high = bridge.count_delays(14, strobes[9] + 2000, strobes[9] + 9000, strobes)
    assert low >= high
    # nor can a count reach back before the strobes it is taken from
    low, high = bridge.count_delays(39_999, strobes[9] + 2000, strobes[9] + 9000, strobes)   # wrap reads it as -25 536
    assert low >= high


def test_the_trigger_must_come_at_the_sensors_own_frame_time():
    # The sensor counts only while each trigger comes within about 0.1 ms of its frame time
    # (findings.md): 120 fps (line length 612) counts at 8 328 us, and 680 written by hand at
    # 9 253 us; 10 ms against 120 fps restarted the count every frame.
    assert bridge.frame_time_matches(757, 612, 8328)
    assert bridge.frame_time_matches(757, 680, 9253)
    assert not bridge.frame_time_matches(757, 612, 10000)
    assert not bridge.frame_time_matches(757, 816, 10000)     # 90 fps is 11.1 ms
    assert not bridge.frame_time_matches(757, 680, 8328)


def test_trigger_mode_is_read_from_the_sensor_itself():
    assert bridge.triggered(0x2958)          # measured with backlight_compensation=2
    assert not bridge.triggered(0x205C)      # measured free-running
    assert not bridge.triggered(0x2958 | bridge.STREAM_BIT)


def test_a_timed_read_brackets_the_transfer_that_reads_the_sensor_and_no_other():
    import time

    class Slow(FakeBridge):
        def __call__(self, fd, request, arg):
            unit, selector, code, size, ptr = struct.unpack('<BBBxH2xQ', arg)
            time.sleep(0.02)                       # every transfer is slow, as on the bus
            if (code, selector) == (bridge.GET_CUR, 5):
                self.read_at = time.monotonic() * 1e6
            super().__call__(fd, request, arg)
            time.sleep(0.02)

    fake = Slow({bridge.FRAME_COUNT: 812})
    value, start, end = bridge.Sensor('/dev/null', ioctl=fake, fd=-1).read_timed(bridge.FRAME_COUNT)
    assert value == 812
    assert start <= fake.read_at <= end and end - start < 60_000     # one transfer, not four
