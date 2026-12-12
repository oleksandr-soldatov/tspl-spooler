import argparse

import pytest
from conftest import LETTER, frame, parse_jobs, requires_poppler

from tspl_spooler.cli import main, parse_format
from tspl_spooler.convert import LabelFormat


def test_parse_format():
    assert parse_format("4x6=101x152:3") == ("4x6", LabelFormat(101, 152, 3))
    assert parse_format("62mm=62x29.5") == ("62mm", LabelFormat(62, 29.5, 0))


@pytest.mark.parametrize("spec", ["4x6", "4x6=101", "../x=1x1", "failed=10x10", "a=1x1:"])
def test_parse_format_rejects(spec):
    with pytest.raises(argparse.ArgumentTypeError):
        parse_format(spec)


@requires_poppler
def test_convert_writes_one_job_per_printed_page(tmp_path, make_pdf):
    pdf = make_pdf("two.pdf", [(*LETTER, frame(36, 36, 288, 432)), (*LETTER, []), (*LETTER, frame(36, 36, 100, 50))])
    out = tmp_path / "out.tspl"
    assert main(["convert", str(pdf), "-o", str(out), "--format", "62x29=62x29", "--label", "62x29"]) == 0
    assert [job[0] for job in parse_jobs(out.read_bytes())] == [("62", "29")] * 2


def test_unknown_default_format_exits(tmp_path):
    with pytest.raises(SystemExit, match="unknown --default-format"):
        main(["watch", "--dir", str(tmp_path), "--default-format", "nope"])
