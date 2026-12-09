"""The AprilGrid tool: Kalibr's layout, exact millimetres, and a PDF whose index is right."""
import importlib.util
import re
from pathlib import Path

spec = importlib.util.spec_from_file_location('aprilgrid', Path(__file__).parent.parent / 'tools' / 'aprilgrid.py')
aprilgrid = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aprilgrid)


def test_the_tag_is_the_largest_whole_millimetre_that_fits_the_paper():
    assert aprilgrid.layout('a4', 7, 5, 0.3) == 25.0
    assert aprilgrid.layout('a3', 7, 5, 0.3) == 38.0


def test_the_pdf_draws_each_tag_where_kalibr_expects_it_at_exact_size(monkeypatch):
    drawn = []
    monkeypatch.setattr(aprilgrid, 'tag_bits', lambda i: drawn.append(i) or [[(r + c) % 2 == 0 for c in range(6)] for r in range(6)])
    data = aprilgrid.pdf('a4', 7, 5, 25.0, 0.3)
    assert drawn == list(range(35))                          # id = columns x row + column
    # every object the index names starts where the index says
    xref = int(re.search(rb'startxref\n(\d+)', data).group(1))
    offsets = [int(v) for v in re.findall(rb'(\d{10}) 00000 n', data[xref:])]
    assert all(data[o:].startswith(f'{n} 0 obj'.encode()) for n, o in enumerate(offsets, 1))
    # tag 0 is the bottom-left square: 25 mm, at the first gap from the grid's corner
    squares = re.findall(rb'0 g ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) re f', data)
    sizes = {round(float(w) / aprilgrid.PT, 3) for _, _, w, h in squares}
    assert 25.0 in sizes and 7.5 in sizes                    # the tags, and the corner squares
    # Kalibr's two-bit border: the white cells start two cells (5 mm) inside each tag
    whites = re.findall(rb'1 g ([\d.]+) ([\d.]+) [\d.]+ [\d.]+ re f', data)
    assert len(whites) == 35 * 18
    lowest_x = min(float(x) for x, _ in whites) / aprilgrid.PT
    tag0_x = min(float(x) for x, _, w, _ in squares if round(float(w) / aprilgrid.PT, 3) == 25.0) / aprilgrid.PT
    assert abs(lowest_x - tag0_x - 2 * 2.5) < 0.01 or abs(lowest_x - tag0_x - 3 * 2.5) < 0.01
