import pytest
from conftest import LABEL_4X6, LETTER, bitmap_from_rows, frame, parse_jobs, requires_poppler, rows_from_bitmap

from tspl_spooler.convert import (
    LabelFormat,
    fit_page,
    ink_bbox,
    is_label_sized,
    page_to_tspl,
    parse_pbm,
    rotate_clockwise,
)

DPI = 203
LABEL_4X6_MM = LabelFormat(101, 152, side_margin_mm=3)
# 101 x 152 mm at 203 dpi, with the 3 mm side margin and 1.5 mm crop margin
LABEL_W, LABEL_H, SIDE, CROP = 807, 1215, 24, 12


def test_parse_pbm_inverts_and_keeps_leading_whitespace_bytes():
    im = parse_pbm(b"P4\n9 2\n\x20\x00\xff\x80")
    assert (im.width, im.height, im.row_bytes) == (9, 2, 2)
    assert im.data == b"\xdf\xff\x00\x7f"


def test_parse_pbm_rejects_other_formats_and_truncated_data():
    with pytest.raises(ValueError):
        parse_pbm(b"P5\n2 2\n255\n\x00\x00\x00\x00")
    with pytest.raises(ValueError):
        parse_pbm(b"P4\n16 2\n\x00\x00\x00")


def test_rotate_clockwise():
    im = bitmap_from_rows(["#..",
                           "..#"])
    assert rows_from_bitmap(rotate_clockwise(im)) == [".#",
                                                      "..",
                                                      "#."]


def test_rotate_four_times_is_identity_across_byte_boundaries():
    im = bitmap_from_rows(["#.........#", "...#.......", ".........##"])
    turned = im
    for _ in range(4):
        turned = rotate_clockwise(turned)
    assert turned == im


def test_ink_bbox():
    assert ink_bbox(bitmap_from_rows(["....", "...."])) is None
    im = bitmap_from_rows(["..........",
                           "......#...",
                           "........#.",
                           ".........."])
    assert ink_bbox(im) == (6, 1, 9, 3)


@pytest.mark.parametrize("size, expected", [
    ((800, 1200), True),
    ((1200, 800), True),
    ((812, 1218), True),
    ((800, 1500), False),
    ((1700, 2200), False),
])
def test_is_label_sized(size, expected):
    assert is_label_sized(*size, LABEL_W, LABEL_H) is expected


@requires_poppler
def test_label_sized_page_prints_as_laid_out(make_pdf):
    mark = [(20, LABEL_4X6[1] - 40, 20, 20)]
    pdf = make_pdf("label.pdf", [(*LABEL_4X6, mark)])
    im = fit_page(str(pdf), LABEL_W, LABEL_H, DPI, SIDE)
    assert abs(im.width - (LABEL_W - 2 * SIDE)) <= 1
    assert im.height <= LABEL_H
    _left, _top, right, bottom = ink_bbox(im)
    assert right < im.width // 4 and bottom < im.height // 4, "a label sized page must not be cropped to its ink"


@requires_poppler
def test_label_on_letter_page_is_cropped_to_fill_the_label(make_pdf):
    pdf = make_pdf("letter.pdf", [(*LETTER, frame(36, LETTER[1] - 36 - 432, 288, 432))])
    im = fit_page(str(pdf), LABEL_W, LABEL_H, DPI, SIDE)
    assert abs(im.width - (LABEL_W - 2 * SIDE)) <= 1
    assert im.height < LABEL_H - 2 * CROP
    left, top, right, bottom = ink_bbox(im)
    assert left <= 2 and top <= 2 and right >= im.width - 2 and bottom >= im.height - 2


@requires_poppler
def test_landscape_content_is_turned_for_a_portrait_label(make_pdf):
    pdf = make_pdf("landscape.pdf", [(*LETTER, frame(36, 36, 432, 288))])
    im = fit_page(str(pdf), LABEL_W, LABEL_H, DPI, SIDE)
    assert im.height > im.width
    assert abs(im.width - (LABEL_W - 2 * SIDE)) <= 1


@requires_poppler
def test_portrait_content_is_turned_for_a_landscape_label(make_pdf):
    pdf = make_pdf("small.pdf", [(*LETTER, frame(100, 300, 100, 200))])
    im = fit_page(str(pdf), 400, 200, DPI)
    assert im.width > im.height
    assert im.width <= 400 and im.height <= 200


@requires_poppler
def test_blank_page_gives_no_job(make_pdf):
    pdf = make_pdf("blank.pdf", [(*LETTER, [])])
    assert page_to_tspl(str(pdf), LABEL_4X6_MM, DPI) is None


@requires_poppler
def test_tspl_job_is_centred_on_the_label(make_pdf):
    pdf = make_pdf("letter.pdf", [(*LETTER, frame(36, 36, 288, 432))])
    [(size, x, y, row_bytes, height, data)] = parse_jobs(page_to_tspl(str(pdf), LABEL_4X6_MM, DPI))
    assert size == ("101", "152")
    # only the padded row width is in the job, the image is up to 7 dots narrower
    assert (LABEL_W - row_bytes * 8) // 2 <= x <= (LABEL_W - row_bytes * 8 + 7) // 2
    assert y == (LABEL_H - height) // 2
    assert len(data) == row_bytes * height
