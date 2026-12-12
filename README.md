# tspl-spooler

Print PDFs over wifi on a USB thermal label printer that speaks TSPL. I built it for a Hotlabel S8 plugged into a
Raspberry Pi Zero 2 W running CUPS. Other TSPL printers (Xprinter, iDPRT and the like) take the same commands, but the
S8 is the only one I've tested.

Shipping labels from carriers and marketplaces usually come as a Letter or A4 page with the 4x6 label in one corner.
Scaling the whole page onto a 4x6 label gives you a tiny unreadable label. tspl-spooler finds the printed area of the
page, crops to it, turns it sideways when the content is landscape, and scales it to fill the label. Pages that are
already label sized print as laid out.

## How it works

```
phone / laptop --IPP--> CUPS queue "Label_4x6" --cups-pdf--> /var/spool/tspl-spooler/4x6/job_12-label.pdf
                                                                         |
                                             tspl-spooler watch <--------+
                                                     |  split into pages, crop, rotate, scale, convert to TSPL
                                                     v
                                               /dev/usb/lp0 --USB--> printer
```

Every label format gets its own CUPS queue. Each queue is a cups-pdf instance that saves jobs as PDFs into its own
subdirectory, and the subdirectory decides the label size. tspl-spooler checks the directories every second, splits
each PDF into pages, prints them in order and deletes the files.

A PDF that fails to convert moves to `failed/` next to it and the rest of the queue keeps printing. When the printer is
off or unplugged, pages stay in the directory and print once it's back.

## Requirements

- A Debian-based Linux machine with the printer on USB. I use Raspberry Pi OS Lite.
- Python 3.9 or newer and poppler-utils. There are no Python dependencies.
- [uv](https://docs.astral.sh/uv/getting-started/installation/) to install it.

## Install

```sh
git clone https://github.com/oleksandr-soldatov/tspl-spooler
cd tspl-spooler
sudo UV="$(command -v uv)" deploy/install.sh
```

The script is safe to rerun after a `git pull`. It:

- installs cups, printer-driver-cups-pdf, poppler-utils and avahi-daemon
- installs `tspl-spooler` into `/usr/local/bin`
- creates `/var/spool/tspl-spooler/4x6` and `/var/spool/tspl-spooler/50x25`
- adds the shared CUPS queues `Label_4x6` (the default) and `Label_50x25`
- installs and starts `tspl-spooler.service`

## Printing

Pick the queue that matches the labels in the printer. Paper size and scaling in the print dialog don't matter,
tspl-spooler crops and scales every page itself.

You can also copy PDFs straight into a spool directory, for example
`scp label.pdf pi@labelprinter:/var/spool/tspl-spooler/50x25/`. Files in `/var/spool/tspl-spooler` itself print as 4x6.

Shipping labels have names and addresses on them. They sit in the spool directory until printed, and files in
`failed/` stay there until you delete them.

## Label formats

Two formats are built in. `4x6` is 101 x 152 mm with a 3 mm blank strip on the left and right, because the S8 clips
anything printed right up to those edges. `50x25` is 50 x 25 mm.

To add one, add it to `FORMATS` and `QUEUE_INFO` at the top of `deploy/install.sh` and rerun it. Then list every
format in `/etc/default/tspl-spooler`, since `--format` replaces the built-in list:

```sh
EXTRA_ARGS=--format 4x6=101x152:3 --format 50x25=50x25 --format 62x29=62x29
```

The format is `NAME=WIDTHxHEIGHT[:SIDE_MARGIN]` in mm. Restart with `sudo systemctl restart tspl-spooler`.

## Configuration

`/etc/default/tspl-spooler` sets the spool directory, the printer device and extra options.
`tspl-spooler watch --help` lists the options.

## Trying a PDF without the service

`convert` writes the TSPL for every page of a PDF to a file, stdout or the printer:

```sh
tspl-spooler convert label.pdf -o /dev/usb/lp0
tspl-spooler convert label.pdf --label 50x25 -o label.tspl
```

## Troubleshooting

- `journalctl -fu tspl-spooler` logs every split, print and failure.
- `lpstat -t` shows the CUPS queues and pending jobs. cups-pdf writes its logs to `/var/log/cups/`.
- If a job leaves CUPS but no PDF shows up in the spool directory, check the cups-pdf log. With AppArmor enabled, the
  CUPS profile can stop cups-pdf from writing outside its default directories, and `dmesg | grep -i apparmor` shows
  the denials.
- To see why a file ended up in `failed/`, run `tspl-spooler convert failed/<file>.pdf -o /dev/null`.
- If content is cut off at the left or right edge, raise the side margin of that format.

## Development

```sh
uv sync
uv run pytest
uv run ruff check
uv run shellcheck deploy/install.sh
```

The tests that render PDFs need poppler on the machine (`apt install poppler-utils` or `brew install poppler`) and are skipped
without it. The tests build their PDFs in code, so they need no sample labels.

## Alternatives

[LPrint](https://www.msweet.org/lprint/) is a full IPP Everywhere label printer application with experimental TSPL
support. If your PDFs are already label sized, try it first. tspl-spooler is for full-page shipping labels that need
cropping.

## Credits

The PDF to TSPL conversion started from James Wah's [pdf2tspl](https://github.com/abrasive/pdf2tspl).

## License

MIT
