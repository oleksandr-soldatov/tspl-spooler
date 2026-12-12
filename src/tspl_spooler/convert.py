"""Turns one PDF page into a TSPL print job, cropping and rotating it to fit the label."""

from __future__ import annotations

import dataclasses
import re
import subprocess

# pages within this fraction of the label size print as laid out, anything else is cropped to its printed content
LABEL_SIZE_TOLERANCE = 0.1
# blank border kept around cropped content on the label
CROP_MARGIN_MM = 1.5
# resolution used to measure a page and find its printed content
DETECT_DPI = 150

_PBM_HEADER = re.compile(rb"P4\s+(\d+)\s+(\d+)\s")
_INVERT = bytes(255 - i for i in range(256))


@dataclasses.dataclass(frozen=True)
class LabelFormat:
    width_mm: float
    height_mm: float
    # minimum blank strip along the label's left and right edges, for printers that clip content running to the edge
    side_margin_mm: float = 0


@dataclasses.dataclass(frozen=True)
class Bitmap:
    """One bit per pixel, rows padded to whole bytes. 1 is blank, as TSPL expects (the inverse of PBM)."""

    width: int
    height: int
    data: bytes

    @property
    def row_bytes(self) -> int:
        return (self.width + 7) // 8


def parse_pbm(pbm: bytes) -> Bitmap:
    header = _PBM_HEADER.match(pbm)
    if header is None:
        raise ValueError("pdftoppm did not produce a raw PBM image")
    bitmap = Bitmap(int(header[1]), int(header[2]), pbm[header.end():].translate(_INVERT))
    if len(bitmap.data) != bitmap.row_bytes * bitmap.height:
        raise ValueError("truncated PBM image")
    return bitmap


def render_page(pdf_path: str, *pdftoppm_args: str) -> Bitmap:
    """Renders the first page of a PDF in black and white."""
    pbm = subprocess.run(["pdftoppm", "-mono", "-singlefile", *pdftoppm_args, pdf_path],
                         check=True, stdout=subprocess.PIPE).stdout
    return parse_pbm(pbm)


def rotate_clockwise(im: Bitmap) -> Bitmap:
    width, height = im.height, im.width
    row_bytes = (width + 7) // 8
    # start blank and copy the printed (0) pixels over
    data = bytearray(b'\xff' * (row_bytes * height))
    for y in range(im.height):
        new_x = width - 1 - y
        mask = ~(0x80 >> (new_x % 8)) & 0xff
        for x in range(im.width):
            if not im.data[y * im.row_bytes + x // 8] & (0x80 >> (x % 8)):
                data[x * row_bytes + new_x // 8] &= mask
    return Bitmap(width, height, bytes(data))


def ink_bbox(im: Bitmap) -> tuple[int, int, int, int] | None:
    """Returns the (left, top, right, bottom) pixel bounds of printed pixels, or None for a blank page."""
    row_bytes = im.row_bytes
    rows = [im.data[y * row_bytes:(y + 1) * row_bytes] for y in range(im.height)]
    blank = b'\xff' * row_bytes
    ink_rows = [y for y, row in enumerate(rows) if row != blank]
    if not ink_rows:
        return None
    # 1 is blank, so AND-ing the rows leaves a 0 in every column that has ink in any row
    bits = row_bytes * 8
    columns = (1 << bits) - 1
    for row in rows[ink_rows[0]:ink_rows[-1] + 1]:
        columns &= int.from_bytes(row, 'big')
    ink = ~columns & ((1 << bits) - 1)
    left = bits - ink.bit_length()
    right = bits - (ink & -ink).bit_length() + 1
    return left, ink_rows[0], right, ink_rows[-1] + 1


def is_label_sized(width: float, height: float, label_width: float, label_height: float) -> bool:
    return any(abs(w - label_width) <= LABEL_SIZE_TOLERANCE * label_width and
               abs(h - label_height) <= LABEL_SIZE_TOLERANCE * label_height
               for w, h in ((width, height), (height, width)))


def fit_page(pdf_path: str, max_width: int, max_height: int, dpi: float, side_margin: int = 0) -> Bitmap | None:
    """Renders a page to fit within max_width x max_height pixels, or returns None if it is blank."""
    page = render_page(pdf_path, '-r', str(DETECT_DPI))
    bbox = ink_bbox(page)
    if bbox is None:
        return None

    to_label = dpi / DETECT_DPI
    if is_label_sized(page.width * to_label, page.height * to_label, max_width, max_height):
        left, top, right, bottom = 0, 0, page.width, page.height
        margin = 0
    else:
        # pad by a pixel so ink right on the bounds isn't clipped when rendered at a higher resolution
        left, top = max(bbox[0] - 1, 0), max(bbox[1] - 1, 0)
        right, bottom = min(bbox[2] + 1, page.width), min(bbox[3] + 1, page.height)
        margin = round(CROP_MARGIN_MM / 25.4 * dpi)
    margin_x, margin_y = max(margin, side_margin), margin
    crop_width, crop_height = right - left, bottom - top

    # portrait content on a landscape label (or the other way round): render it sideways so the longest sides line up
    rotate = (crop_width - crop_height) * (max_width - max_height) < 0
    if rotate:
        max_width, max_height = max_height, max_width
        # the label's left and right edges are the top and bottom of the image before it's turned
        margin_x, margin_y = margin_y, margin_x

    scale = min((max_width - 2 * margin_x) / crop_width, (max_height - 2 * margin_y) / crop_height)
    im = render_page(pdf_path, '-r', '%.4f' % (DETECT_DPI * scale),
                     '-x', str(int(left * scale)), '-y', str(int(top * scale)),
                     '-W', str(int(crop_width * scale)), '-H', str(int(crop_height * scale)))

    if im.width > max_width or im.height > max_height:
        raise ValueError(f"rendered {im.width}x{im.height} px, larger than the {max_width}x{max_height} px label")
    return rotate_clockwise(im) if rotate else im


def tspl_job(label: LabelFormat, x: int, y: int, image: Bitmap) -> bytes:
    """A TSPL job that prints image once, with its top left corner at (x, y) dots."""
    return b"".join([
        b"\r\n\r\nSIZE %s mm,%s mm\r\nCLS\r\n" % (_mm(label.width_mm), _mm(label.height_mm)),
        b"BITMAP %d,%d,%d,%d,0," % (x, y, image.row_bytes, image.height),
        image.data,
        b"\r\nPRINT 1,1\r\n",
    ])


def page_to_tspl(pdf_path: str, label: LabelFormat, dpi: float) -> bytes | None:
    """Converts the first page of a PDF to a TSPL job centred on the label, or None if the page is blank."""
    label_width = _dots(label.width_mm, dpi)
    label_height = _dots(label.height_mm, dpi)
    image = fit_page(pdf_path, label_width, label_height, dpi, _dots(label.side_margin_mm, dpi))
    if image is None:
        return None
    return tspl_job(label, (label_width - image.width) // 2, (label_height - image.height) // 2, image)


def _dots(mm: float, dpi: float) -> int:
    return round(mm / 25.4 * dpi)


def _mm(value: float) -> bytes:
    return format(value, "g").encode()
