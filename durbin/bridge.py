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
import bisect
import ctypes
import fcntl
import os
import struct
import time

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
        return self.read_timed(register)[0]

    def read_timed(self, register):
        """The register, with the host monotonic times (us) around the one transfer that reads it.

        Of the four transfers only GET selector 5 runs the I2C read; the others set its address
        and fetch the result from the bridge's RAM. A read of 22 ms is placed by these bounds.
        """
        for attempt in range(2):
            query(self.fd, SET_CUR, SEL_ADDRESS, struct.pack('<H', register), self._ioctl)
            start = time.monotonic() * 1e6
            query(self.fd, GET_CUR, SEL_VALUE, bytes(2), self._ioctl)
            end = time.monotonic() * 1e6
            query(self.fd, SET_CUR, SEL_RAM_POINTER, struct.pack('<I', RESULT_RAM), self._ioctl)
            value = result_word(query(self.fd, GET_CUR, SEL_RAM_WORD, bytes(4), self._ioctl))
            # About 1 read in 2 900 comes back 0 when the counts on both sides of it continue
            # (findings.md): read a 0 again, which a register that is really 0 survives.
            if value:
                break
        return value, start, end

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


def count_delays(value, start_us, end_us, strobes_us):
    """The delays from a strobe to the counter's step that a read of FRAME_COUNT allows.

    The bridge restarts its sensor at every new stream, from 0xFFFF, so a read during a
    stream counts that stream's exposures; strobes_us are that stream's strobe rises and
    start_us, end_us bound the read's I2C transfer, all on the controller clock. Having
    counted e, the sensor's count stepped some delay d after strobe e - 1 and not yet after
    strobe e. Returns (lowest, highest) d; every read of a sensor must admit one d, which
    one exposure missed or added moves by a whole period. The counter is 16 bits, wrapping
    every 546 s at 120 Hz, so e is taken as the one nearest the strobes risen by then.
    """
    e = (value + 1) % 0x10000
    e += 0x10000 * round((bisect.bisect_right(strobes_us, end_us) - e) / 0x10000)
    if not 0 <= e <= len(strobes_us):
        return float('inf'), float('-inf')          # more exposures than strobes, or fewer than none
    lowest = start_us - strobes_us[e] if e < len(strobes_us) else float('-inf')
    highest = end_us - strobes_us[e - 1] if e >= 1 else float('inf')
    return lowest, highest


FRAME_LENGTH, LINE_LENGTH = 0x300A, 0x300C
# The pixel clock, from the one frame time measured to count: 757 lines of 612 at 8 328 us.
PIXEL_CLOCK_HZ = 757 * 612 / 8328e-6
FRAME_TIME_TOLERANCE_US = 50    # half the edge measured at 90 fps (11 000 us against 11 104)


def frame_time_us(frame_length, line_length):
    return frame_length * line_length / PIXEL_CLOCK_HZ * 1e6


def frame_time_matches(frame_length, line_length, period_us):
    """In trigger mode the sensor counts only while each trigger comes within about 0.1 ms of
    its own frame time; a trigger off it restarts the count (findings.md). The bridge sets the
    frame time from the UVC rate, so the rate asked for must match the trigger period."""
    return abs(frame_time_us(frame_length, line_length) - period_us) <= FRAME_TIME_TOLERANCE_US


RESET_REGISTER = 0x301A
STREAM_BIT, GPI_EN_BIT = 1 << 2, 1 << 8


def triggered(reset_register):
    """The sensor waits for its trigger pin: GPI enabled, free-running stream off (findings.md)."""
    return bool(reset_register & GPI_EN_BIT) and not reset_register & STREAM_BIT
