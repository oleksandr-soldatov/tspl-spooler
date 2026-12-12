#!/usr/bin/env bash
# Turns a Debian-based machine (Raspberry Pi OS included) with a USB TSPL label printer into a network print server:
# a shared CUPS queue per label format saves each job as a PDF into its spool subdirectory,
# and tspl-spooler prints it from there. Safe to rerun, e.g. after pulling a new version.
#
# Usage: sudo UV="$(command -v uv)" deploy/install.sh
#
# Adding a label format: add it to FORMATS and QUEUE_INFO below, rerun, then list every format with
# --format in EXTRA_ARGS in /etc/default/tspl-spooler.
set -euo pipefail

SPOOL_DIR=/var/spool/tspl-spooler
FORMATS=(4x6 50x25)
declare -A QUEUE_INFO=([4x6]="Label printer - 4x6 in" [50x25]="Label printer - 50x25 mm")
DEFAULT_FORMAT=4x6

if [[ $EUID -ne 0 ]]; then
    echo "Run as root: sudo UV=\"\$(command -v uv)\" $0" >&2
    exit 1
fi
UV=${UV:-$(command -v uv || true)}
if [[ -z $UV ]]; then
    echo "uv not found. Install it (https://docs.astral.sh/uv/getting-started/installation/), then run:" >&2
    echo "  sudo UV=\"\$(command -v uv)\" $0" >&2
    exit 1
fi
cd "$(dirname "$0")/.."

echo "==> Installing CUPS, cups-pdf and poppler"
apt-get install -y cups printer-driver-cups-pdf poppler-utils avahi-daemon

echo "==> Installing tspl-spooler to /usr/local/bin"
UV_TOOL_DIR=/opt/uv-tools UV_TOOL_BIN_DIR=/usr/local/bin \
    "$UV" tool install --force --compile-bytecode --python /usr/bin/python3 .

echo "==> Creating $SPOOL_DIR"
# world-writable and sticky like /tmp: cups-pdf saves each job as the user who printed it
install -d -m 1777 "$SPOOL_DIR"
for format in "${FORMATS[@]}"; do
    install -d -m 1777 "$SPOOL_DIR/$format"
done

echo "==> Configuring CUPS queues"
model=$(lpinfo -m | awk '/CUPS-PDF_noopt/ { print $1; exit }')
if [[ -z $model ]]; then
    echo "The CUPS-PDF driver is missing from 'lpinfo -m'" >&2
    exit 1
fi
for format in "${FORMATS[@]}"; do
    cat > "/etc/cups/cups-pdf-$format.conf" <<EOF
# Written by tspl-spooler deploy/install.sh, rerunning it overwrites this file
Out $SPOOL_DIR/$format
AnonDirName $SPOOL_DIR/$format
# prefix every file with its job id, so jobs with the same title don't overwrite each other and print in order
Label 1
AnonUMask 0077
UserUMask 0077
DecodeHexStrings 1
EOF
    lpadmin -p "Label_$format" -E -v "cups-pdf:/$format" -m "$model" -D "${QUEUE_INFO[$format]}" \
        -o printer-is-shared=true -o printer-error-policy=retry-job
done
lpadmin -d "Label_$DEFAULT_FORMAT"
cupsctl --share-printers

echo "==> Starting tspl-spooler.service"
install -m 644 deploy/tspl-spooler.service /etc/systemd/system/tspl-spooler.service
if [[ ! -e /etc/default/tspl-spooler ]]; then
    install -m 644 deploy/tspl-spooler.default /etc/default/tspl-spooler
fi
systemctl daemon-reload
systemctl enable tspl-spooler
systemctl restart tspl-spooler

echo
lpstat -v
echo "Done. Watch the log with: journalctl -fu tspl-spooler"
