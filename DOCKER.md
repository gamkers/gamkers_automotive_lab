# Running the Gamkers CAN lab in Docker

The whole lab (dashboard, ICSim, can-utils, background CAN traffic) runs in one
container, `gamkers-lab`, built from `Dockerfile` and started by `compose.yaml`.

## Everyday commands

| Command | What it does |
|---|---|
| `lab docker` | Switch to Docker mode: turns off the native services, builds the image, starts the container |
| `lab native` | Switch back to the native systemd services |
| `lab start` / `stop` / `restart` / `status` | Work in both modes |
| `lab logs` | Container log (dashboard + ICSim) |
| `lab shell` | Shell inside the container, for `candump vcan0`, `cansend`, `cansniffer` ... |
| `lab rebuild` | Rebuild the image after you change the dashboard code |
| `lab autostart on\|off` | Start (or not) with the Pi at boot |

Without the `lab` script:

```bash
sudo docker compose up -d --build
```

## How it works

- **vcan0 lives inside the container.** The container makes its own vcan0 in its own
  network namespace. Only the `NET_ADMIN` capability is needed: no `--privileged`
  and no host networking. The host's vcan0 is a different bus, so run can-utils
  through `lab shell`.
- **Host requirement:** the `vcan` kernel module (`/etc/modules-load.d/can.conf` loads it at boot).
- **ICSim window:** the container uses the Pi desktop through the mounted `/tmp/.X11-unix`.
  It runs as UID 1000, which the X server already allows (`SI:localuser:sunrise`).
  On a Pi without a desktop, set `LAB_ICSIM=0`.
- **Recordings:** `dashboard/recordings` is shared with the container.
- **Unprivileged:** the dashboard and ICSim run as user `lab` with every capability dropped.
- **Boot:** `restart: unless-stopped` brings the container back after a reboot.
  ICSim waits until the desktop is up.

## Security

- Port 8000 is published on all interfaces so other computers on the LAN can reach it.
- Docker's port publishing bypasses host firewalls such as ufw. Never port-forward
  8000 on the router.
- To keep the dashboard on the Pi only:

  ```bash
  LAB_BIND=127.0.0.1 sudo -E docker compose up -d
  ```

- Docker needs sudo here. The lab user is deliberately not in the `docker` group,
  because membership in that group is equivalent to root.

## Moving to another machine

Build on the target (arm64 or x86-64), or copy the image:

```bash
sudo docker save gamkers/can-lab | gzip > can-lab.tar.gz
```

```bash
gunzip -c can-lab.tar.gz | sudo docker load
```

The target needs Docker and `sudo modprobe vcan`. Copy `compose.yaml` with the image.
