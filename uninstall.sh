#!/bin/bash
# bar-gtk uninstaller
# run with: sudo ./uninstall.sh

set -e

if [ "$EUID" -ne 0 ]; then
  echo "Please run as root (sudo ./uninstall.sh)"
  exit 1
fi

echo "==> Removing bar-gtk..."

if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ] && command -v bar-gtk &> /dev/null; then
    USER_UID="$(id -u "$SUDO_USER" 2>/dev/null || true)"
    USER_RUNTIME="/run/user/$USER_UID"
    if [ -n "$USER_UID" ]; then
        if command -v runuser &> /dev/null; then
            runuser -u "$SUDO_USER" -- env XDG_RUNTIME_DIR="$USER_RUNTIME" bar-gtk --stop 2>/dev/null || true
        else
            su - "$SUDO_USER" -c "XDG_RUNTIME_DIR='$USER_RUNTIME' bar-gtk --stop" 2>/dev/null || true
        fi
    fi
fi

rm -rf /usr/share/bar-gtk
rm -f  /usr/bin/bar-gtk
rm -f  /usr/share/applications/com.marley.bar-gtk.desktop
rm -f  /usr/share/icons/hicolor/scalable/apps/com.marley.bar-gtk.svg
for size in 16 24 32 48 64 128 256 512; do
    rm -f "/usr/share/icons/hicolor/${size}x${size}/apps/com.marley.bar-gtk.png"
done

update-desktop-database -q 2>/dev/null || true
gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true

echo "==> Uninstall complete."
echo "Note: User config (~/.config/bar-gtk), cache (~/.cache/bar-gtk), and autostart (~/.config/autostart/bar-gtk.desktop) were preserved."
