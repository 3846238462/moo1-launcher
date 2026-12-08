#!/bin/sh
# moo-launcher installer.
#
# Copies the launcher into ~/.local/opt/moo-launcher/ and the desktop
# entry into ~/.local/share/applications/. No build step, no root.
# The emulator (dosbox-staging) is a separate Flatpak; this script
# checks for it and says so plainly if it is missing.
set -eu

if [ -z "${HOME:-}" ]; then
    echo "install.sh: HOME is not set; cannot determine install locations." >&2
    exit 1
fi

SRC_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
OPT_DIR="$HOME/.local/opt/moo-launcher"
APP_DIR="$HOME/.local/share/applications"
FLATPAK_ID="io.github.dosbox-staging"

command -v python3 >/dev/null 2>&1 || {
    echo "moo-launcher needs Python 3.10 or newer, which was not found on PATH." >&2
    exit 1
}

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
    echo "moo-launcher needs Python 3.10 or newer; found: $(python3 --version 2>&1)." >&2
    exit 1
}

mkdir -p "$OPT_DIR" "$APP_DIR"
cp "$SRC_DIR/src/launcher.py" "$OPT_DIR/launcher.py"
chmod +x "$OPT_DIR/launcher.py"
# Write the desktop entry with python3 (already required above): a sed
# substitution would corrupt the path if $HOME contained characters
# such as &, | or \, and an Exec path containing a space must be
# quoted per the desktop-entry spec.
python3 - "$SRC_DIR/moo-launcher.desktop" "$OPT_DIR" "$APP_DIR/moo-launcher.desktop" <<'PYEOF'
import sys
template_path, opt_dir, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(template_path).read()
exec_path = opt_dir + "/launcher.py"
if " " in exec_path:
    exec_path = '"' + exec_path + '"'
text = text.replace("@OPTDIR@/launcher.py", exec_path)
text = text.replace("@OPTDIR@", opt_dir)
with open(out_path, "w") as f:
    f.write(text)
PYEOF

echo "Installed: $OPT_DIR/launcher.py"
echo "Desktop entry: $APP_DIR/moo-launcher.desktop"

if command -v flatpak >/dev/null 2>&1 && flatpak info "$FLATPAK_ID" >/dev/null 2>&1; then
    echo "Emulator found: $FLATPAK_ID"
else
    echo "NOTE: the emulator Flatpak ($FLATPAK_ID) is not installed yet."
    echo "The launcher is installed, but the game cannot start until you run:"
    echo "    flatpak install flathub $FLATPAK_ID"
fi

echo "Done. Look for 'MOO1 Launcher' in your application launcher."
