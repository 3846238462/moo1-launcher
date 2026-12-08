#!/bin/sh
# moo-launcher uninstaller.
#
# Removes the launcher program, its desktop entry, and its settings.
# Save backups are KEPT by default and their location is printed —
# they may be the only copies of your games. Pass --purge to remove
# them too. Your game files and screenshots are never touched.
set -eu

if [ -z "${HOME:-}" ]; then
    echo "uninstall.sh: HOME is not set; refusing to guess removal locations." >&2
    exit 1
fi

OPT_DIR="$HOME/.local/opt/moo-launcher"
APP_DIR="$HOME/.local/share/applications"
CONFIG_DIR="$HOME/.config/moo-launcher"
DATA_DIR="$HOME/.local/share/moo-launcher"

PURGE=0
if [ "${1:-}" = "--purge" ]; then
    PURGE=1
fi

rm -rf "$OPT_DIR"
rm -f "$APP_DIR/moo-launcher.desktop"
rm -rf "$CONFIG_DIR"
echo "Removed: the launcher, its desktop entry, and its settings."

if [ "$PURGE" -eq 1 ]; then
    rm -rf "$DATA_DIR"
    echo "Removed: save backups (--purge)."
elif [ -d "$DATA_DIR/backups" ]; then
    echo "Kept: your save backups in $DATA_DIR/backups"
    echo "Delete that folder by hand, or re-run with --purge, to remove them."
fi

echo "Done. Your game files and screenshots were not touched."
