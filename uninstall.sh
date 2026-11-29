#!/bin/bash
# Removes Pi 5 Fan Control. Fan control goes back to the kernel (config.txt).
set -euo pipefail
[ "$EUID" -eq 0 ] || exec sudo "$0" "$@"

systemctl disable --now pi5-fan.service 2>/dev/null || true
rm -f /etc/systemd/system/pi5-fan.service
systemctl daemon-reload
rm -rf /usr/local/lib/pi5-fan /etc/pi5-fan
rm -f /usr/local/bin/pi5-fan-control \
      /usr/share/applications/pi5-fan-control.desktop \
      /usr/share/icons/hicolor/scalable/apps/pi5-fan.svg

echo "Removed. Any curve saved to /boot/firmware/config.txt stays in place"
echo "(backups are in /boot/firmware/config.txt.pi5fan-*.bak)."
