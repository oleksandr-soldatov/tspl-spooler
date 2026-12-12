"""Watches a directory and its label format subdirectories for PDFs and prints every page as a label."""

from __future__ import annotations

import logging
import os
import re
import stat
import subprocess
import time

from .convert import LabelFormat, page_to_tspl

log = logging.getLogger(__name__)

# single pages split out of a dropped PDF, these are complete as soon as they appear
PAGE_PREFIX = "onepage-"
FAILED_DIR = "failed"


def natural_sort_key(name: str) -> list:
    return [int(part) if part.isdecimal() else part for part in re.split(r'(\d+)', name)]


class Spooler:
    """
    Prints PDFs dropped into directory as labels, the label format is picked by subdirectory
    (directory/<format name>/), files in directory itself print as default_format.

    Each PDF is split into single pages first, so a failure part way through only reprints what's left.
    Files are removed once printed, files that can't be converted are moved to a failed/ subdirectory.
    """

    def __init__(self, directory: str, formats: dict[str, LabelFormat], default_format: str, device: str,
                 dpi: float):
        self.directory = directory
        self.formats = formats
        self.device = device
        self.dpi = dpi
        self.format_dirs = {directory: default_format}
        for name in formats:
            self.format_dirs[os.path.join(directory, name)] = name
        # (size, mtime) of files waiting to be split, as last seen
        self._pending: dict[str, tuple[int, int]] = {}
        self._printer_error: str | None = None

    def prepare(self) -> None:
        """Creates missing format subdirectories with the owner and mode of the monitored directory."""
        st = os.stat(self.directory)
        for format_dir in self.format_dirs:
            if os.path.isdir(format_dir):
                continue
            os.mkdir(format_dir)
            try:
                os.chown(format_dir, st.st_uid, st.st_gid)
            except PermissionError:
                log.warning("Cannot give %s the owner of %s", format_dir, self.directory)
            os.chmod(format_dir, stat.S_IMODE(st.st_mode))

    def run(self, interval: float = 1) -> None:
        self.prepare()
        log.info("Monitoring %s, printing to %s", self.directory, self.device)
        while True:
            self.poll()
            time.sleep(interval)

    def poll(self) -> None:
        for format_dir, format_name in self.format_dirs.items():
            self._process_directory(format_dir, format_name)

    def _process_directory(self, directory: str, format_name: str) -> None:
        try:
            names = sorted((name for name in os.listdir(directory)
                            if not name.startswith('.') and os.path.isfile(os.path.join(directory, name))),
                           key=natural_sort_key)
        except OSError as e:
            log.error("Cannot list %s: %s", directory, e)
            return
        self._forget_missing(directory, names)

        for name in names:
            path = os.path.join(directory, name)
            if not name.startswith(PAGE_PREFIX):
                if self._settled(path):
                    self._split(path)
            elif not self._print_page(path, format_name):
                # printer unavailable, leave the rest queued in order for the next poll
                return

    def _settled(self, path: str) -> bool:
        """A file is ready once it's unchanged since the previous poll, so jobs still being written are left alone."""
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return False
        signature = (st.st_size, st.st_mtime_ns)
        previous = self._pending.get(path)
        self._pending[path] = signature
        return st.st_size > 0 and previous == signature

    def _forget_missing(self, directory: str, names: list[str]) -> None:
        present = {os.path.join(directory, name) for name in names}
        for path in [p for p in self._pending if os.path.dirname(p) == directory and p not in present]:
            del self._pending[path]

    def _split(self, path: str) -> None:
        directory, file_name = os.path.split(path)
        # name pages after the source so PDFs split in the same pass don't overwrite each other's pages
        stem = os.path.splitext(file_name)[0].replace("%", "_")
        try:
            subprocess.run(["pdfseparate", path, os.path.join(directory, f"{PAGE_PREFIX}{stem}-%d.pdf")], check=True)
        except (OSError, subprocess.CalledProcessError) as e:
            self._fail(path, e)
            return
        os.remove(path)
        del self._pending[path]
        log.info("Split %s into pages", path)

    def _print_page(self, path: str, format_name: str) -> bool:
        """Prints and removes a single page PDF, returns False if the printer can't be written to."""
        try:
            # without O_CREAT, so a disconnected printer is an error instead of a new regular file at the device path
            printer = os.fdopen(os.open(self.device, os.O_WRONLY | os.O_APPEND), 'ab')
        except OSError as e:
            self._printer_unavailable(e)
            return False

        with printer:
            try:
                tspl = page_to_tspl(path, self.formats[format_name], self.dpi)
            except Exception as e:  # noqa: BLE001 - whatever breaks on one page mustn't hold up the queue
                self._fail(path, e)
                return True

            if tspl is None:
                log.info("Skipping blank page %s", path)
            else:
                try:
                    printer.write(tspl)
                    printer.flush()
                except OSError as e:
                    self._printer_unavailable(e)
                    return False
                if self._printer_error is not None:
                    log.info("Printer %s is available again", self.device)
                    self._printer_error = None
                log.info("Printed %s as a %s label", path, format_name)
        os.remove(path)
        return True

    def _printer_unavailable(self, error: OSError) -> None:
        if str(error) != self._printer_error:
            log.error("Cannot write to printer %s (%s), will keep retrying", self.device, error)
            self._printer_error = str(error)

    def _fail(self, path: str, error: Exception) -> None:
        failed_dir = os.path.join(os.path.dirname(path), FAILED_DIR)
        os.makedirs(failed_dir, exist_ok=True)
        os.replace(path, os.path.join(failed_dir, os.path.basename(path)))
        self._pending.pop(path, None)
        log.error("Cannot print %s (%s), moved it to %s", path, error, failed_dir)
