#!/bin/bash
# Installs Pi 5 Fan Control: the background service + the desktop app.
set -euo pipefail
[ "$EUID" -eq 0 ] || exec sudo "$0" "$@"

HERE="$(cd "$(dirname "$0")" && pwd)"
APP_USER="${SUDO_USER:-}"
if [ -z "$APP_USER" ] || [ "$APP_USER" = "root" ]; then
  echo "Run this as your normal user (it will ask for sudo):  ./install.sh"
  exit 1
fi
APP_GROUP="$(id -gn "$APP_USER")"

if [ ! -d /sys/devices/platform/cooling_fan ]; then
  echo "Warning: no Pi 5 fan controller found. Is the fan plugged into the FAN header?"
fi

if ! python3 -c "import tkinter" 2>/dev/null; then
  echo "Installing python3-tk…"
  apt-get install -y python3-tk
fi

install -d -m 755 /usr/local/lib/pi5-fan
install -m 755 "$HERE/pi5_fan_daemon.py" /usr/local/lib/pi5-fan/
install -m 755 "$HERE/pi5_fan_gui.py"    /usr/local/lib/pi5-fan/
ln -sf /usr/local/lib/pi5-fan/pi5_fan_gui.py /usr/local/bin/pi5-fan-control

# Settings folder the app (your user) can write and the service (root) reads.
install -d -m 2775 -o root -g "$APP_GROUP" /etc/pi5-fan
if [ ! -f /etc/pi5-fan/settings.json ]; then
  cat > /etc/pi5-fan/settings.json <<'EOF'
{
  "mode": "auto",
  "manual_percent": 65,
  "kick_start": true,
  "curve": [
    {"temp": 55, "speed": 35, "hyst": 5},
    {"temp": 63, "speed": 55, "hyst": 5},
    {"temp": 70, "speed": 78, "hyst": 5},
    {"temp": 77, "speed": 98, "hyst": 5}
  ]
}
EOF
fi
chown "$APP_USER:$APP_GROUP" /etc/pi5-fan/settings.json
chmod 664 /etc/pi5-fan/settings.json

install -m 644 "$HERE/pi5-fan.service" /etc/systemd/system/pi5-fan.service
install -m 644 "$HERE/pi5-fan.svg" /usr/share/icons/hicolor/scalable/apps/pi5-fan.svg
install -m 644 "$HERE/pi5-fan-control.desktop" /usr/share/applications/pi5-fan-control.desktop
gtk-update-icon-cache -q /usr/share/icons/hicolor 2>/dev/null || true

systemctl daemon-reload
systemctl enable --now pi5-fan.service
systemctl restart pi5-fan.service

echo
echo "Done. Open it from the menu: Preferences → Pi 5 Fan Control"
echo "or run:  pi5-fan-control"
