from __future__ import annotations

import argparse
import logging
import os
import re
import subprocess
import sys
import tempfile
from importlib.metadata import version

from .convert import LabelFormat, page_to_tspl
from .spooler import FAILED_DIR, Spooler, natural_sort_key

DEFAULT_FORMATS = {
    # the Hotlabel S8 clips 4x6 content that runs to the left and right edges
    "4x6": LabelFormat(101, 152, side_margin_mm=3),
    "50x25": LabelFormat(50, 25),
}
# Hotlabel S8
DEFAULT_DPI = 203

log = logging.getLogger('tspl_spooler')

_FORMAT_SPEC = re.compile(r"([A-Za-z0-9][\w.-]*)=(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(?::(\d+(?:\.\d+)?))?")


def parse_format(spec: str) -> tuple[str, LabelFormat]:
    match = _FORMAT_SPEC.fullmatch(spec)
    if match is None:
        raise argparse.ArgumentTypeError(f"expected NAME=WIDTHxHEIGHT[:SIDE_MARGIN] in mm, got {spec!r}")
    name, width, height, side_margin = match.groups()
    if name == FAILED_DIR:
        raise argparse.ArgumentTypeError(f"{FAILED_DIR!r} is reserved for files that could not be printed")
    return name, LabelFormat(float(width), float(height), float(side_margin or 0))


def _describe(formats: dict[str, LabelFormat]) -> str:
    return ', '.join(f'{name}={f.width_mm:g}x{f.height_mm:g}:{f.side_margin_mm:g}' for name, f in formats.items())


def build_parser() -> argparse.ArgumentParser:
    label_options = argparse.ArgumentParser(add_help=False)
    label_options.add_argument(
        '--format', action='append', type=parse_format, metavar='NAME=WxH[:SIDE]',
        help='label format in mm, with an optional blank strip along the left and right edges; repeat for more '
             f'formats. Replaces the defaults: {_describe(DEFAULT_FORMATS)}')
    label_options.add_argument('--dpi', type=float, default=DEFAULT_DPI,
                               help='printer resolution (default: %(default)s)')

    parser = argparse.ArgumentParser(prog='tspl-spooler', description='Prints PDFs on TSPL label printers.')
    parser.add_argument('--version', action='version', version='%(prog)s ' + version('tspl-spooler'))
    commands = parser.add_subparsers(dest='command', required=True)

    watch = commands.add_parser(
        'watch', parents=[label_options],
        help='print PDFs dropped into a directory',
        description='Monitors a directory for PDF files and prints every page on the label printer. The label format '
                    'is picked by subdirectory (DIR/<format name>/), files in DIR itself print as the default format. '
                    'Files are removed after printing, files that cannot be converted are moved to failed/.')
    watch.add_argument('--dir', required=True, help='directory to monitor for arriving PDF files')
    watch.add_argument('--device', default='/dev/usb/lp0', help='label printer device (default: %(default)s)')
    watch.add_argument('--default-format', help='format for files dropped directly into DIR (default: the first one)')
    watch.add_argument('--interval', type=float, default=1, help='seconds between checks (default: %(default)s)')

    convert = commands.add_parser('convert', parents=[label_options], help='convert a PDF to TSPL once',
                                  description='Converts every page of a PDF to TSPL, one label per page.')
    convert.add_argument('pdf', help='PDF file to convert')
    convert.add_argument('-o', '--output', default='-',
                         help='file or printer device to write to, - for stdout (default: %(default)s)')
    convert.add_argument('--label', help='format to print as (default: the first one)')
    return parser


def convert_pdf(pdf: str, label: LabelFormat, dpi: float) -> list[bytes]:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdfseparate", pdf, os.path.join(tmp, "page-%d.pdf")], check=True)
        pages = sorted(os.listdir(tmp), key=natural_sort_key)
        jobs = [page_to_tspl(os.path.join(tmp, page), label, dpi) for page in pages]
    return [job for job in jobs if job is not None]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    formats = dict(args.format) if args.format else dict(DEFAULT_FORMATS)
    first_format = next(iter(formats))

    if args.command == 'watch':
        default_format = args.default_format or first_format
        if default_format not in formats:
            sys.exit(f"tspl-spooler: unknown --default-format {default_format!r}, known: {', '.join(formats)}")
        Spooler(args.dir, formats, default_format, args.device, args.dpi).run(args.interval)
        return 0

    label = args.label or first_format
    if label not in formats:
        sys.exit(f"tspl-spooler: unknown --label {label!r}, known: {', '.join(formats)}")
    jobs = convert_pdf(args.pdf, formats[label], args.dpi)
    if not jobs:
        log.warning("%s has no printed content", args.pdf)
    if args.output == '-':
        sys.stdout.buffer.write(b"".join(jobs))
    else:
        with open(args.output, 'wb') as out:
            out.write(b"".join(jobs))
    return 0
