"""The capture reads what OpenCV hides: each frame's sequence number and its camera PTS.

Kutum, 2026-12-09: the DECXIN's UVC metadata node carries a PTS on every frame
(48 MHz camera clock) and an SCR on every USB packet; the frame identity rests
on that PTS, so the parser and the pairing are checked here without hardware.
"""
import struct

from durbin.capture import BUFFER_SIZE, VIDIOC_DQBUF, VIDIOC_REQBUFS, Pairer, first_pts, unpack_buffer


def entry(pts=None, scr=None, ns=0, sof=0):
    flags, body = 0x80, b''          # end-of-header; PTS 0x04 and SCR 0x08 added below
    if pts is not None:
        flags |= 0x04
        body += struct.pack('<I', pts)
    if scr is not None:
        flags |= 0x08
        body += struct.pack('<IH', *scr)
    return struct.pack('<QHBB', ns, sof, 2 + len(body), flags) + body


def test_the_ioctl_codes_are_the_kernels_for_a_64_bit_host():
    assert BUFFER_SIZE == 88
    assert VIDIOC_DQBUF == 0xC0585611 and VIDIOC_REQBUFS == 0xC0145608


def test_the_pts_is_read_from_the_first_header_that_carries_one():
    data = entry(scr=(5, 1)) + entry(pts=1308443059, scr=(1308491804, 1411)) + entry(pts=7, scr=(9, 2))
    assert first_pts(data) == 1308443059


def test_a_buffer_with_no_pts_has_none_and_a_torn_entry_is_not_read():
    assert first_pts(entry(scr=(5, 1))) is None
    assert first_pts(entry(pts=42, scr=(1, 1))[:13]) is None


def test_a_dequeued_buffer_gives_its_index_sequence_and_length():
    raw = bytearray(BUFFER_SIZE)
    struct.pack_into('<IIII', raw, 0, 3, 1, 219619, 0)
    struct.pack_into('<I', raw, 56, 812)
    assert unpack_buffer(raw) == (3, 219619, 812)


def test_video_and_metadata_are_paired_by_sequence_only():
    p = Pairer()
    assert p.video(10, b'jpeg10') is None
    assert p.meta(11, 500) is None
    assert p.meta(10, 400) == (10, 400, b'jpeg10')
    assert p.video(11, b'jpeg11') == (11, 500, b'jpeg11')


def test_a_frame_whose_metadata_never_comes_is_dropped_and_counted():
    p = Pairer(keep=4)
    for seq in range(10):
        p.video(seq, b'x')
    assert p.unpaired >= 6 and p.meta(9, 1) == (9, 1, b'x')


def test_a_camera_whose_link_is_gone_is_missing_not_a_crash(tmp_path):
    import pytest
    from durbin.capture import metadata_node
    with pytest.raises(FileNotFoundError):
        metadata_node(str(tmp_path / 'mongla_cam_forward'))     # a udev link with no camera behind it
    assert metadata_node('/dev/video2') == '/dev/video3'
