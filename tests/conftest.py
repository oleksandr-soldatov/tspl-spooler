import re
import shutil

import pytest

from tspl_spooler.convert import Bitmap

LETTER = (612, 792)
LABEL_4X6 = (288, 432)

requires_poppler = pytest.mark.skipif(not (shutil.which("pdftoppm") and shutil.which("pdfseparate")),
                                      reason="needs poppler-utils (pdftoppm, pdfseparate)")


def frame(x, y, width, height, thickness=4):
    """Rectangles outlining a box, in points from the page's bottom left corner."""
    return [(x, y, width, thickness), (x, y + height - thickness, width, thickness),
            (x, y, thickness, height), (x + width - thickness, y, thickness, height)]


def build_pdf(pages):
    """A minimal PDF, pages are (width, height, rectangles) in points, rectangles are filled black."""
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode()]
    for i, (width, height, rects) in enumerate(pages):
        content = "".join(f"{x} {y} {w} {h} re f\n" for x, y, w, h in rects).encode()
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
                       f"/Contents {4 + 2 * i} 0 R >>".encode())
        objects.append(b"<< /Length %d >>\nstream\n%sendstream" % (len(content), content))

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(pdf)


def bitmap_from_rows(rows):
    """Builds a bitmap from strings where '#' is ink, e.g. ['#..', '.#.']."""
    width = len(rows[0])
    row_bytes = (width + 7) // 8
    data = bytearray(b'\xff' * (row_bytes * len(rows)))
    for y, row in enumerate(rows):
        for x, pixel in enumerate(row):
            if pixel == '#':
                data[y * row_bytes + x // 8] &= ~(0x80 >> (x % 8)) & 0xff
    return Bitmap(width, len(rows), bytes(data))


def rows_from_bitmap(im):
    return [''.join('.' if im.data[y * im.row_bytes + x // 8] & (0x80 >> (x % 8)) else '#'
                    for x in range(im.width)) for y in range(im.height)]


TSPL_JOB = re.compile(rb"\r\n\r\nSIZE ([\d.]+) mm,([\d.]+) mm\r\nCLS\r\nBITMAP (\d+),(\d+),(\d+),(\d+),0,")


def parse_jobs(tspl):
    """Splits concatenated TSPL jobs into (size, x, y, row_bytes, height, data) tuples."""
    jobs = []
    pos = 0
    while pos < len(tspl):
        match = TSPL_JOB.match(tspl, pos)
        assert match, f"no TSPL job at byte {pos}"
        width_mm, height_mm, x, y, row_bytes, height = match.groups()
        end = match.end() + int(row_bytes) * int(height)
        assert tspl[end:end + 13] == b"\r\nPRINT 1,1\r\n"
        jobs.append(((width_mm.decode(), height_mm.decode()), int(x), int(y), int(row_bytes), int(height),
                     tspl[match.end():end]))
        pos = end + 13
    return jobs


@pytest.fixture
def make_pdf(tmp_path):
    def make(name, pages, directory=None):
        path = (directory or tmp_path) / name
        path.write_bytes(build_pdf(pages))
        return path
    return make
