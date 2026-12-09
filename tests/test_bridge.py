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


def test_the_counter_is_counted_across_its_wrap_and_absent_when_the_sensor_is_off():
    assert bridge.exposures_between(10, 250) == 240
    assert bridge.exposures_between(65500, 34) == 70       # measured: a 600 s run wraps once
    assert bridge.exposures_between(0xFFFF, 250) is None
    assert bridge.exposures_between(250, 0xFFFF) is None


def test_trigger_mode_is_read_from_the_sensor_itself():
    assert bridge.triggered(0x2958)          # measured with backlight_compensation=2
    assert not bridge.triggered(0x205C)      # measured free-running
    assert not bridge.triggered(0x2958 | bridge.STREAM_BIT)
