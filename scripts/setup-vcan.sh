#!/bin/bash
# Create and bring up vcan0 (idempotent). Run with sudo.
set -e
modprobe can
modprobe can_raw
modprobe vcan
ip link show vcan0 >/dev/null 2>&1 || ip link add dev vcan0 type vcan
ip link set vcan0 up
ip -br link show vcan0
