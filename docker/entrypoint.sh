#!/bin/bash
# Container entrypoint: create vcan0 (as root, needs NET_ADMIN), then run the
# dashboard and ICSim as the unprivileged 'lab' user with every capability dropped.
set -u
CH=${CAN_CHANNEL:-vcan0}

if ! ip link show "$CH" >/dev/null 2>&1; then
  if ! ip link add dev "$CH" type vcan 2>/dev/null; then
    echo "ERROR: cannot create $CH."
    echo "  - On the host run:  sudo modprobe vcan"
    echo "  - Start the container with:  --cap-add NET_ADMIN"
    exit 1
  fi
fi
ip link set "$CH" up
echo "[lab] $CH is up"

AS_LAB=(setpriv --reuid="$LAB_UID" --regid="$LAB_UID" --init-groups
        --inh-caps=-all --bounding-set=-all --no-new-privs)

# ICSim needs the host X display (mounted at /tmp/.X11-unix). Keep retrying, so
# the container can start at boot before the desktop has logged in.
if [ "${ICSIM:-1}" = 1 ]; then
  (
    cd /opt/icsim || exit
    n=${DISPLAY#*:}; n=${n%%.*}
    said=""
    while true; do
      if [ -S "/tmp/.X11-unix/X$n" ]; then
        echo "[lab] starting ICSim on display $DISPLAY"
        "${AS_LAB[@]}" ./icsim "$CH"
        echo "[lab] ICSim exited ($?), restarting in 4s"
      elif [ -z "$said" ]; then
        echo "[lab] waiting for X display $DISPLAY (mount /tmp/.X11-unix) - ICSim will start when it appears"
        said=1
      fi
      sleep 4
    done
  ) &
fi

echo "[lab] dashboard on port 8000"
exec "${AS_LAB[@]}" uvicorn app:app --host 0.0.0.0 --port 8000
