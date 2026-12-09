"""The AR0234's registers, through the DECXIN camera bridge's own vendor interface.

The bridge (Sunplus 1bcf:2cd1) has a sensor-register pair on its extension unit 4,
found in its firmware (docs/findings.md, *The camera bridge*):

- SET selector 4 (two bytes, little-endian): the sensor register address;
- GET selector 5: an I2C read of that register. The reply is always zero; the
  value lands in the bridge's RAM at 0x00F9 (a big-endian word);
- SET selector 5 (two bytes): an I2C write of that register;
- SET selector 0x1A (four bytes): a RAM address; GET selector 0x1B: four bytes from it.

Nothing here reaches the bridge's flash. Selectors 7-14, 22 and SET 0x1B are never
sent, and a write to the sensor's one-time-programmable registers is refused.
Sensor writes are volatile: the bridge reloads its set-up at the next stream start.
The sensor answers only while its camera streams; idle, every read gives 0xFFFF.
"""
import ctypes
import fcntl
import os
import struct

UNIT = 4
SET_CUR, GET_CUR = 0x01, 0x81
SEL_ADDRESS, SEL_VALUE, SEL_RAM_POINTER, SEL_RAM_WORD = 0x04, 0x05, 0x1A, 0x1B
RESULT_RAM = 0x00F8                     # the word at 0x00F9, read as the four bytes from 0x00F8
OTP_REGISTERS = range(0x304A, 0x3056)   # the AR0234's OTP control; a write there can be permanent
ALLOWED = {(SET_CUR, SEL_ADDRESS), (GET_CUR, SEL_VALUE), (SET_CUR, SEL_VALUE),
           (SET_CUR, SEL_RAM_POINTER), (GET_CUR, SEL_RAM_WORD)}
UVCIOC_CTRL_QUERY = (3 << 30) | (16 << 16) | (ord('u') << 8) | 0x21


def query(fd, code, selector, data, ioctl=fcntl.ioctl):
    """One extension-unit request; refuses anything outside ALLOWED. Returns the reply bytes."""
    if (code, selector) not in ALLOWED:
        raise ValueError(f'request {code:#04x} on selector {selector:#04x} is not one this module sends')
    buf = ctypes.create_string_buffer(bytes(data), len(data))
    ioctl(fd, UVCIOC_CTRL_QUERY, struct.pack('<BBBxH2xQ', UNIT, selector, code, len(data), ctypes.addressof(buf)))
    return buf.raw


def result_word(reply):
    """The sensor value from GET 0x1B at RESULT_RAM: the bridge sends the big-endian long low byte first."""
    memory = reply[::-1]                # bytes 0x00F8, 0x00F9, 0x00FA, 0x00FB
    return memory[1] << 8 | memory[2]


class Sensor:
    """One camera's AR0234. Open it on the camera's video node."""

    def __init__(self, video_path, ioctl=fcntl.ioctl, fd=None):
        self._ioctl = ioctl
        self.fd = os.open(os.path.realpath(video_path), os.O_RDWR) if fd is None else fd

    def read(self, register):
        query(self.fd, SET_CUR, SEL_ADDRESS, struct.pack('<H', register), self._ioctl)
        query(self.fd, GET_CUR, SEL_VALUE, bytes(2), self._ioctl)
        query(self.fd, SET_CUR, SEL_RAM_POINTER, struct.pack('<I', RESULT_RAM), self._ioctl)
        return result_word(query(self.fd, GET_CUR, SEL_RAM_WORD, bytes(4), self._ioctl))

    def write(self, register, value):
        if register in OTP_REGISTERS:
            raise ValueError(f'{register:#06x} is an OTP register; writing it can change the sensor for good')
        query(self.fd, SET_CUR, SEL_ADDRESS, struct.pack('<H', register), self._ioctl)
        query(self.fd, SET_CUR, SEL_VALUE, struct.pack('<H', value), self._ioctl)

    def close(self):
        os.close(self.fd)


# Everything the bridge configures that decides what an exposure is: the window, the
# frame and line length, integration, read mode, every gain, the stream and trigger
# bits, embedded data, test pattern. Measured identical on both cameras under the sync
# set-up (findings.md); what differs between the two chips are per-die trims and live
# status words, which are left out.
MATCHED = (0x3002, 0x3004, 0x3006, 0x3008, 0x300A, 0x300C, 0x3012, 0x3014, 0x301A, 0x3028,
           0x3040, 0x3056, 0x3058, 0x305A, 0x305C, 0x305E, 0x3060, 0x3064, 0x3070, 0x30CE, 0x31AE)
FRAME_COUNT = 0x303A
NO_FRAME = 0xFFFF


def mismatched(left, right, registers=MATCHED):
    """Registers whose values differ between two sensors: {register: (left, right)}."""
    return {r: (left.read(r), right.read(r)) for r in registers if left.read(r) != right.read(r)}


def exposures_between(first, last):
    """Exposures a sensor counted between two reads of FRAME_COUNT, or None if it was off.

    The counter is 16 bits, wrapping every 546 s at 120 Hz: read it more often than that,
    and compare each step with the strobes sent, which is how a restart shows.
    """
    if NO_FRAME in (first, last):
        return None
    return (last - first) % 0x10000


RESET_REGISTER = 0x301A
STREAM_BIT, GPI_EN_BIT = 1 << 2, 1 << 8


def triggered(reset_register):
    """The sensor waits for its trigger pin: GPI enabled, free-running stream off (findings.md)."""
    return bool(reset_register & GPI_EN_BIT) and not reset_register & STREAM_BIT
