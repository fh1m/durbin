#!/usr/bin/env python3
"""Write a Kalibr AprilGrid as a PDF at exact size, and the target file Kalibr reads.

    python3 tools/aprilgrid.py --paper a4 --out ~/print/durbin-aprilgrid-a4

The grid is Kalibr's: tag36h11 with a black border two bits wide (Kalibr's detector expects
two; the usual AprilTag has one), so a tag is 10 x 10 cells and tagSize is the whole black
square; tag id = columns x row + column counted from the bottom left; tags tagSpacing x
tagSize apart; a black square at every crossing of the gaps. The
PDF draws in millimetres with no scaling; print it at 100 % ("actual size"), then measure
the 100 mm bar and one tag's black square. If the tag is not the size written beside it,
put the measured size in the .yaml (tagSize, metres) before calibrating. Mount the print
flat on glass or composite panel: a target that bends is a calibration that lies.

Only the tag bit patterns come from OpenCV (cv2.aruco, DICT_APRILTAG_36h11); the PDF is
written here so nothing rescales it.
"""
import argparse
from pathlib import Path

PAPER_MM = {'a4': (297.0, 210.0), 'a3': (420.0, 297.0)}     # landscape
MARGIN_MM = 12.0
TEXT_MM = 14.0          # room under the grid for the scale bar and the label
PT = 72.0 / 25.4        # points per millimetre


BORDER_BITS = 2        # Kalibr's: its detector is built with a black border two bits wide
CELLS = 6 + 2 * BORDER_BITS


def tag_bits(tag_id):
    """The 6 x 6 data bits, top row first: True where the cell is black."""
    import cv2
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    image = cv2.aruco.generateImageMarker(dictionary, tag_id, 8)      # one border bit each side
    return [[image[r][c] < 128 for c in range(1, 7)] for r in range(1, 7)]


def layout(paper, cols, rows, spacing):
    """The largest whole-millimetre tag that fits the paper, with a gap's width all round."""
    width, height = PAPER_MM[paper]
    span_w = cols + (cols + 1) * spacing
    span_h = rows + (rows + 1) * spacing
    size = min((width - 2 * MARGIN_MM) / span_w, (height - 2 * MARGIN_MM - TEXT_MM) / span_h)
    return float(int(size))


def pdf(paper, cols, rows, size, spacing):
    width, height = PAPER_MM[paper]
    gap = spacing * size
    grid_w, grid_h = cols * size + (cols + 1) * gap, rows * size + (rows + 1) * gap
    x0, y0 = (width - grid_w) / 2, MARGIN_MM + TEXT_MM + (height - 2 * MARGIN_MM - TEXT_MM - grid_h) / 2
    ops = ['0 g']

    def rect(x, y, w, h, grey=0):
        ops.append(f'{grey} g {x * PT:.3f} {y * PT:.3f} {w * PT:.3f} {h * PT:.3f} re f')

    cell = size / CELLS
    for row in range(rows):
        for col in range(cols):
            tx, ty = x0 + gap + col * (size + gap), y0 + gap + row * (size + gap)
            rect(tx, ty, size, size)
            bits = tag_bits(cols * row + col)
            for r in range(6):                  # data row 0 is the tag's top
                for c in range(6):
                    if not bits[r][c]:
                        rect(tx + (BORDER_BITS + c) * cell, ty + (CELLS - 1 - BORDER_BITS - r) * cell, cell, cell, grey=1)
    for i in range(cols + 1):                   # a black square at every crossing of the gaps
        for j in range(rows + 1):
            rect(x0 + i * (size + gap), y0 + j * (size + gap), gap, gap)
    rect(x0, MARGIN_MM + 2.0, 100.0, 2.0)       # the 100 mm bar, to check the print scale
    for k in range(11):
        rect(x0 + 10 * k - 0.15, MARGIN_MM + 4.0, 0.3, 2.0)
    label = (f'Durbin AprilGrid {cols}x{rows} tag36h11  tag {size:.0f} mm  spacing {spacing}  '
             f'bar 100 mm  print at 100 %')
    ops.append(f'0 g BT /F1 9 Tf {(x0 + 106) * PT:.2f} {(MARGIN_MM + 2.5) * PT:.2f} Td ({label}) Tj ET')
    content = '\n'.join(ops).encode()
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        (f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width * PT:.3f} {height * PT:.3f}] '
         f'/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>').encode(),
        b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    out += b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets)
    out += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--paper', choices=sorted(PAPER_MM), default='a4')
    ap.add_argument('--cols', type=int, default=7)
    ap.add_argument('--rows', type=int, default=5)
    ap.add_argument('--spacing', type=float, default=0.3)
    ap.add_argument('--out', required=True, help='path without extension; writes .pdf and .yaml')
    args = ap.parse_args()
    size = layout(args.paper, args.cols, args.rows, args.spacing)
    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix('.pdf').write_bytes(pdf(args.paper, args.cols, args.rows, size, args.spacing))
    out.with_suffix('.yaml').write_text(
        "target_type: 'aprilgrid'\n"
        f'tagCols: {args.cols}\ntagRows: {args.rows}\n'
        f'tagSize: {size / 1000:.3f}       # metres: replace with the printed black square, measured\n'
        f'tagSpacing: {args.spacing}\n')
    print(f'{out.with_suffix(".pdf")}: {args.cols} x {args.rows} tags of {size:.0f} mm on {args.paper.upper()}')


if __name__ == '__main__':
    main()
