#!/bin/bash
# bar-gtk installer
# run with: sudo ./install.sh

set -e
cd "$(dirname "$0")"

if [ "$EUID" -ne 0 ]; then
  echo "Please run as root (sudo ./install.sh)"
  exit 1
fi

if ! command -v python3 &> /dev/null; then
  echo "Error: python3 is not installed. Please install Python 3.11 or newer." >&2
  exit 1
fi

if ! python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" &> /dev/null; then
  echo "Error: Python 3.11+ is required." >&2
  exit 1
fi

if ! python3 -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')" &> /dev/null; then
  echo "Warning: GTK4 and Libadwaita Python bindings (python-gobject, gtk4, libadwaita) were not found." >&2
fi

if ! python3 -c "import cairo" &> /dev/null; then
  echo "Warning: pycairo (python-cairo) is not installed. The widget canvas and click through tiles require python-cairo." >&2
fi

if ! python3 -c "import gi; gi.require_version('Gtk4LayerShell', '1.0')" &> /dev/null; then
  echo "Warning: gtk4-layer-shell is not installed. Live Wayland bars require gtk4-layer-shell." >&2
fi

if ! command -v pactl &> /dev/null && ! command -v wpctl &> /dev/null; then
  echo "Warning: neither pactl (libpulse) nor wpctl (wireplumber) is installed. Sound & Volume requires one of them." >&2
fi

echo "==> Installing bar-gtk..."

INSTALL_DIR="/usr/share/bar-gtk"
BIN_DIR="/usr/bin"
APP_DIR="/usr/share/applications"
SCALABLE_ICON_DIR="/usr/share/icons/hicolor/scalable/apps"

mkdir -p "$INSTALL_DIR"
mkdir -p "$APP_DIR"
mkdir -p "$SCALABLE_ICON_DIR"

echo "  -> Copying Python files and assets..."
rm -rf "$INSTALL_DIR/__pycache__" "$INSTALL_DIR/assets"
rm -f "$INSTALL_DIR"/*.py
mkdir -p "$INSTALL_DIR/assets"
cp src/*.py "$INSTALL_DIR/"
cp -R src/assets/. "$INSTALL_DIR/assets/"
chmod 644 "$INSTALL_DIR"/*.py
chmod 755 "$INSTALL_DIR/app.py"
python3 -m compileall -q -f -d "$INSTALL_DIR" "$INSTALL_DIR"
find "$INSTALL_DIR/assets" -type d -exec chmod 755 {} +
find "$INSTALL_DIR/assets" -type f -exec chmod 644 {} +

if [ -f "src/assets/com.marley.bar-gtk.svg" ]; then
    cp "src/assets/com.marley.bar-gtk.svg" "$SCALABLE_ICON_DIR/com.marley.bar-gtk.svg"
    chmod 644 "$SCALABLE_ICON_DIR/com.marley.bar-gtk.svg"
else
    rm -f "$SCALABLE_ICON_DIR/com.marley.bar-gtk.svg"
fi

for size in 16 24 32 48 64 128 256 512; do
    ICON_DIR="/usr/share/icons/hicolor/${size}x${size}/apps"
    mkdir -p "$ICON_DIR"
    if [ -f "src/assets/icons/${size}x${size}/com.marley.bar-gtk.png" ]; then
        cp "src/assets/icons/${size}x${size}/com.marley.bar-gtk.png" "$ICON_DIR/com.marley.bar-gtk.png"
        chmod 644 "$ICON_DIR/com.marley.bar-gtk.png"
    fi
done

echo "  -> Installing .desktop file..."
cp com.marley.bar-gtk.desktop "$APP_DIR/com.marley.bar-gtk.desktop"
chmod 644 "$APP_DIR/com.marley.bar-gtk.desktop"

echo "  -> Creating launcher..."
cat > "$BIN_DIR/bar-gtk" << EOF
#!/bin/sh
export PYTHONPATH="$INSTALL_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 "$INSTALL_DIR/app.py" "\$@"
EOF
chmod 755 "$BIN_DIR/bar-gtk"

update-desktop-database -q 2>/dev/null || true
gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true

# If a live bar daemon was already running for the invoking user, ask it to reexec
# in place so it keeps 100% of the user's real Wayland, WM, and D-Bus session environment
if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
    USER_UID="$(id -u "$SUDO_USER" 2>/dev/null || true)"
    USER_RUNTIME="/run/user/$USER_UID"
    if [ -n "$USER_UID" ] && [ -S "$USER_RUNTIME/bar-gtk.sock" ]; then
        echo "  -> Reloading live bar-gtk daemon with updated code..."
        if command -v runuser &> /dev/null; then
            runuser -u "$SUDO_USER" -- env XDG_RUNTIME_DIR="$USER_RUNTIME" python3 -c "import sys; sys.path.insert(0, '$INSTALL_DIR'); import ipc; ipc.send_ipc_command('reexec', timeout=1.5)" 2>/dev/null || true
        else
            su - "$SUDO_USER" -c "XDG_RUNTIME_DIR='$USER_RUNTIME' python3 -c 'import sys; sys.path.insert(0, \"$INSTALL_DIR\"); import ipc; ipc.send_ipc_command(\"reexec\", timeout=1.5)'" 2>/dev/null || true
        fi
    fi
fi

echo ""
echo "==> Installation complete!"
echo "    Launch 'bar-gtk' from your application menu, or run: bar-gtk"
echo "    Start the live bar directly with: bar-gtk --bar"
echo ""
