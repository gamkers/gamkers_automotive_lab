#!/bin/bash
# Phase 2-3: install tools, persist vcan0, build ICSim. Run as the lab user (uses sudo).
set -e

sudo apt update
sudo DEBIAN_FRONTEND=noninteractive apt install -y git build-essential cmake make gcc g++ pkg-config meson ninja-build \
  libsdl2-dev libsdl2-image-dev libsdl2-ttf-dev can-utils wireshark tshark \
  python3 python3-pip python3-venv iproute2 curl htop

# Persist kernel modules + vcan0 at boot
printf 'can\ncan_raw\nvcan\n' | sudo tee /etc/modules-load.d/can.conf >/dev/null
sudo install -m 755 "$(dirname "$0")/setup-vcan.sh" /usr/local/bin/setup-vcan.sh
sudo tee /etc/systemd/system/gamkers-vcan.service >/dev/null <<'EOF'
[Unit]
Description=Gamkers virtual CAN interface
After=network.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/bin/setup-vcan.sh

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now gamkers-vcan.service

# ICSim
mkdir -p "$HOME/gamkers-lab/tools"
cd "$HOME/gamkers-lab/tools"
[ -d ICSim ] || git clone https://github.com/zombieCraig/ICSim.git
cd ICSim
# upstream ships an x86-64 lib.o and a broken lib.o rule; rebuild natively
rm -f lib.o && gcc -c lib.c -o lib.o
make
ls -l icsim controls
