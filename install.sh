#!/bin/sh
# Adds Warehouse Manager to your app menu. Run from the folder you downloaded it to: ./install.sh
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
python3 -c 'import PySide6' 2>/dev/null || { echo "Needs PySide6: install it with your package manager (e.g. python-pyside6 / python3-pyside6) or: pip install PySide6"; exit 1; }
python3 -c 'import compression.zstd' 2>/dev/null || python3 -c 'from backports import zstd' 2>/dev/null || {
  echo "Needs zstd support: Python 3.14+, or: pip install backports.zstd"; exit 1; }
mkdir -p ~/.local/share/applications ~/.local/share/icons/hicolor/scalable/apps
cp "$DIR/icon.svg" ~/.local/share/icons/hicolor/scalable/apps/warehouse-manager.svg
sed "s|^Exec=.*|Exec=python3 \"$DIR/warehouse_manager.py\"|" "$DIR/warehouse-manager.desktop" > ~/.local/share/applications/warehouse-manager.desktop
echo "Installed. Open \"Warehouse Manager\" from your app menu."
echo "Optional, for the Reconnect button (drive must be in /etc/fstab with a UUID):"
echo "  sudo install -m755 \"$DIR/warehouse-reconnect\" /usr/local/sbin/warehouse-reconnect"
