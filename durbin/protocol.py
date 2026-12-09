"""The controller's serial lines: `D1,<boot>,<message>,<kind>,<fields...>,<crc>`.

Pure parsing, so it runs anywhere and is tested without hardware.
"""
from dataclasses import dataclass


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE, the checksum the firmware appends to every line."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


@dataclass(frozen=True)
class Record:
    boot: int
    message: int
    kind: str
    fields: tuple


@dataclass(frozen=True)
class Edge:
    channel: str   # T = the trigger's loopback, L and R = the two strobe inputs
    high: bool     # level after the edge, at the controller's pin
    time_us: int   # controller clock


def parse_line(line: bytes):
    """One line to a Record, or None when it is not a whole, intact record."""
    line = line.strip()
    if not line.startswith(b'D1,'):
        return None
    body, _, tail = line.rpartition(b',')
    try:
        if int(tail, 16) != crc16(body):
            return None
        parts = body.decode('ascii').split(',')
        return Record(int(parts[1]), int(parts[2]), parts[3], tuple(parts[4:]))
    except (ValueError, IndexError, UnicodeDecodeError):
        return None


def edge_of(record: Record):
    """The Edge an EDGE record carries, or None for any other record."""
    if record.kind != 'EDGE' or len(record.fields) < 3:
        return None
    try:
        return Edge(record.fields[0], record.fields[1] == '1', int(record.fields[2]))
    except ValueError:
        return None


def lost_messages(records) -> int:
    """Messages the controller numbered but the host never received, per boot."""
    lost, last = 0, {}
    for record in records:
        previous = last.get(record.boot)
        if previous is not None and record.message > previous + 1:
            lost += record.message - previous - 1
        last[record.boot] = record.message
    return lost
