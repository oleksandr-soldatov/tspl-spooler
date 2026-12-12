import os
import stat

import pytest
from conftest import LETTER, frame, parse_jobs, requires_poppler

from tspl_spooler.cli import DEFAULT_FORMATS
from tspl_spooler.spooler import Spooler, natural_sort_key

pytestmark = requires_poppler


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "spool"
    root.mkdir()
    return root


@pytest.fixture
def device(tmp_path):
    device = tmp_path / "lp0"
    device.touch()
    return device


def make_spooler(root, device):
    spooler = Spooler(str(root), DEFAULT_FORMATS, "4x6", str(device), 203)
    spooler.prepare()
    return spooler


def drain(spooler, polls=4):
    for _ in range(polls):
        spooler.poll()


def queued_files(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_natural_sort_key():
    names = ["onepage-a-10.pdf", "onepage-a-2.pdf", "onepage-a-1.pdf", "job_9-x.pdf", "job_10-x.pdf"]
    assert sorted(names, key=natural_sort_key) == [
        "job_9-x.pdf", "job_10-x.pdf", "onepage-a-1.pdf", "onepage-a-2.pdf", "onepage-a-10.pdf"]


def test_prints_every_page_in_order_and_removes_the_files(root, device, make_pdf):
    make_pdf("job_1-labels.pdf", [(*LETTER, frame(36, 36, width, 400)) for width in (100, 200, 300)], root)
    drain(make_spooler(root, device))

    jobs = parse_jobs(device.read_bytes())
    assert [size for size, *_ in jobs] == [("101", "152")] * 3
    row_bytes = [job[3] for job in jobs]
    assert row_bytes == sorted(row_bytes) and len(set(row_bytes)) == 3
    assert queued_files(root) == []


def test_label_format_comes_from_the_subdirectory(root, device, make_pdf):
    spooler = make_spooler(root, device)
    make_pdf("small.pdf", [(*LETTER, frame(36, 36, 200, 100))], root / "50x25")
    drain(spooler)
    [(size, *_)] = parse_jobs(device.read_bytes())
    assert size == ("50", "25")


def test_unreadable_file_is_moved_aside_without_blocking_the_queue(root, device, make_pdf):
    (root / "a.pdf").write_bytes(b"not a pdf")
    make_pdf("b.pdf", [(*LETTER, frame(36, 36, 288, 432))], root)
    drain(make_spooler(root, device))

    assert len(parse_jobs(device.read_bytes())) == 1
    assert queued_files(root) == ["failed/a.pdf"]


def test_disconnected_printer_keeps_pages_queued(root, tmp_path, make_pdf):
    device = tmp_path / "usb" / "lp0"
    device.parent.mkdir()
    make_pdf("labels.pdf", [(*LETTER, frame(36, 36, 288, 432))] * 2, root)
    spooler = make_spooler(root, device)
    drain(spooler)

    assert not device.exists(), "a missing printer must not be replaced by a regular file"
    assert queued_files(root) == ["onepage-labels-1.pdf", "onepage-labels-2.pdf"]

    device.touch()
    spooler.poll()
    assert len(parse_jobs(device.read_bytes())) == 2
    assert queued_files(root) == []


def test_file_still_being_written_is_left_alone(root, device, make_pdf):
    spooler = make_spooler(root, device)
    pdf = make_pdf("growing.pdf", [(*LETTER, frame(36, 36, 288, 432))], root)
    spooler.poll()
    with open(pdf, "ab") as f:
        f.write(b"\n% more")
    spooler.poll()
    assert queued_files(root) == ["growing.pdf"]

    drain(spooler)
    assert len(parse_jobs(device.read_bytes())) == 1


def test_blank_and_hidden_files_print_nothing(root, device, make_pdf):
    make_pdf("blank.pdf", [(*LETTER, [])], root)
    (root / ".DS_Store").write_bytes(b"\0\0\0\1Bud1")
    drain(make_spooler(root, device))

    assert device.read_bytes() == b""
    assert queued_files(root) == [".DS_Store"]


def test_format_subdirectories_get_the_mode_of_the_monitored_directory(root, device):
    root.chmod(0o1777)
    make_spooler(root, device)
    for name in DEFAULT_FORMATS:
        assert stat.S_IMODE(os.stat(root / name).st_mode) == 0o1777
