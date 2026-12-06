#!/bin/bash
# Make the lab start on boot: vcan0 (system service), dashboard + ICSim (user services),
# the `lab` command, and a "Gamkers CAN Lab" entry in the desktop menu.
# Run as the lab user (not root):  bash scripts/install-autostart.sh
set -e
[ "$(id -u)" -eq 0 ] && { echo "Run as your normal user, not root."; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"

echo "[1/5] vcan0 at boot (system service)"
sudo systemctl enable --now gamkers-vcan.service

echo "[2/5] user services"
mkdir -p ~/.config/systemd/user
cp "$HERE"/systemd/gamkers-dashboard.service "$HERE"/systemd/gamkers-icsim.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable gamkers-dashboard.service gamkers-icsim.service

echo "[3/5] start user services at boot without waiting for a login (linger)"
sudo loginctl enable-linger "$USER"

echo "[4/5] 'lab' command"
sudo install -m 755 "$HERE/lab" /usr/local/bin/lab

echo "[5/5] desktop menu entry"
mkdir -p ~/.local/share/applications
cat > ~/.local/share/applications/gamkers-lab.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Gamkers CAN Lab
Comment=Start the CAN simulation lab and open the dashboard
Exec=sh -c "/usr/local/bin/lab start && /usr/local/bin/lab open"
Icon=utilities-terminal
Terminal=false
Categories=Development;Education;
EOF

# Stop any copies started by hand so the services own the ports / display.
pkill -f 'uvicorn app:app' 2>/dev/null || true
pkill -x icsim 2>/dev/null || true
pkill -x controls 2>/dev/null || true
sleep 1
systemctl --user restart gamkers-dashboard.service gamkers-icsim.service
sleep 3
lab status
