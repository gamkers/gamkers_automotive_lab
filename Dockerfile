# Gamkers Automotive Security Lab - dashboard + ICSim + can-utils in one image.
#
# The container creates its own vcan0 inside its network namespace, so it needs
# only the NET_ADMIN capability (no --privileged, no host networking). The host
# must have the vcan kernel module loaded (modules cannot be loaded from a container).

# ---- stage 1: build ICSim from source (native for this CPU, e.g. arm64 on the Pi)
FROM debian:bookworm-slim AS icsim
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates build-essential libsdl2-dev libsdl2-image-dev \
 && rm -rf /var/lib/apt/lists/*
ARG ICSIM_REPO=https://github.com/zombieCraig/ICSim.git
ARG ICSIM_COMMIT=2b3333ef866987d8adc9c15ff15b9b9189edf85b
RUN git clone "$ICSIM_REPO" /src && cd /src && git checkout -q "$ICSIM_COMMIT" \
 # upstream ships an x86-64 lib.o and a broken lib.o rule; rebuild it natively
 && rm -f lib.o && gcc -c lib.c -o lib.o \
 && make icsim controls

# ---- stage 2: runtime
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends can-utils iproute2 tini libsdl2-2.0-0 libsdl2-image-2.0-0 \
 && rm -rf /var/lib/apt/lists/*

# Unprivileged user the lab runs as. Keep the UID equal to the desktop user on the
# host so ICSim may use the X display and recordings stay owned by that user.
ARG LAB_UID=1000
RUN useradd -u "$LAB_UID" -m -s /bin/bash lab

COPY --from=icsim /src/icsim /src/controls /opt/icsim/
COPY --from=icsim /src/art /opt/icsim/art
COPY --from=icsim /src/data /opt/icsim/data

COPY dashboard/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir -r /tmp/requirements.lock && rm /tmp/requirements.lock

WORKDIR /app
COPY dashboard/app.py /app/app.py
COPY dashboard/static /app/static
RUN mkdir -p /app/recordings && chown lab:lab /app/recordings
COPY docker/entrypoint.sh /usr/local/bin/lab-entrypoint

ENV CAN_CHANNEL=vcan0 \
    ICSIM_LOG=/opt/icsim/data/sample-can.log \
    ICSIM=1 \
    DISPLAY=:0 \
    # SDL 2.26 finds "no displays" via XRandR when no monitor is plugged in (headless/VNC Pi)
    SDL_VIDEO_X11_XRANDR=0 \
    LAB_UID=${LAB_UID} \
    PYTHONUNBUFFERED=1

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/state', timeout=4)" || exit 1

# tini -g forwards stop signals to the whole process group (dashboard + ICSim)
ENTRYPOINT ["tini", "-g", "--", "lab-entrypoint"]
