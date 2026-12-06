"""Gamkers Automotive Lab - dashboard + virtual vehicle controller.

* Reads every frame on a SocketCAN interface (default vcan0) and streams a live
  snapshot to browsers over WebSocket.
* Vehicle controller (replaces ICSim's `controls`): a whitelisted set of actions
  (throttle/brake levels, signals, door locks, noise) becomes ICSim-format frames.
* Capture & replay: record traffic, save it as candump -L logs, replay with an ID
  filter / speed / loop. Replay only ever transmits on CHANNEL (the virtual bus).
* Rate-based intrusion detection: flags IDs arriving much faster than their learned
  rate (e.g. a replay or spoof competing with the real ECU).
* Set CONTROLS=0 to make the dashboard strictly read-only (no controller, no replay).
"""
import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import can
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

BASE = Path(__file__).parent
REC_DIR = BASE / "recordings"
REC_DIR.mkdir(exist_ok=True)
CHANNEL = os.environ.get("CAN_CHANNEL", "vcan0")
CONTROLS = os.environ.get("CONTROLS", "1") != "0"
NOISE_LOG = os.environ.get(
    "ICSIM_LOG", str(Path.home() / "gamkers-lab/tools/ICSim/data/sample-can.log"))
PUSH_HZ = 10
RECENT = 60
LOG_FRAMES = 20000
MAX_KPH = 240.0
MAX_REC_FRAMES = 300_000
MAX_UPLOAD = 30 * 1024 * 1024
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
LINE_RE = re.compile(r"^\((\d+(?:\.\d+)?)\)\s+\S+\s+([0-9A-Fa-f]{1,8})#([0-9A-Fa-f]{0,16})\s*$")


def _i(name, default):
    return int(os.environ.get(name, default), 0)


# ICSim default (non-randomized) layout. Override for `icsim -r` seeds if needed.
SPEED_ID, SPEED_POS = _i("SPEED_ID", "0x244"), _i("SPEED_POS", "3")
SIGNAL_ID, SIGNAL_POS = _i("SIGNAL_ID", "0x188"), _i("SIGNAL_POS", "0")
DOOR_ID, DOOR_POS = _i("DOOR_ID", "0x19B"), _i("DOOR_POS", "2")
KNOWN_IDS = {SPEED_ID: "Speed", SIGNAL_ID: "Turn signals", DOOR_ID: "Door locks"}
DOOR_NAMES = ["FRONT-L", "FRONT-R", "REAR-L", "REAR-R"]

# ------------------------------------------------------------------------- event feed
EVENTS = deque(maxlen=200)
_ev_lock = threading.Lock()
_ev_seq = 0


def event(lvl, msg, cid=None, kind="sys"):
    """lvl: info|ok|warn|alert. kind 'decode' events hide the ID unless hints are on."""
    global _ev_seq
    with _ev_lock:
        _ev_seq += 1
        EVENTS.append({"n": _ev_seq, "ts": time.strftime("%H:%M:%S"), "lvl": lvl, "msg": msg,
                       "id": f"{cid:03X}" if cid is not None else None, "kind": kind})


# --------------------------------------------------------------------------- bus state
class CanState:
    def __init__(self):
        self.lock = threading.Lock()
        self.connected = False
        self.error = ""
        self.fphase = None
        self.finder = {"base": {}, "act": {}}
        self.rec = None
        self.quiet_until = 0.0  # suppress "new ID" events (noise toggles, resets)
        self.reset()

    def reset(self):
        with self.lock:
            self.total = 0
            self.ids = {}
            self.recent = deque(maxlen=RECENT)
            self.log = deque(maxlen=LOG_FRAMES)
            self.started = time.time()
            self.quiet_until = time.time() + 8
            self.fps, self._bucket, self._bucket_t = 0, 0, time.time()
            self.decoded = {"speed": 0.0, "left": False, "right": False,
                            "doors": [True] * 4, "t_speed": 0, "t_signal": 0, "t_door": 0}

    def add(self, msg: can.Message):
        now = time.time()
        d = bytes(msg.data)
        aid = msg.arbitration_id
        with self.lock:
            self.total += 1
            self._bucket += 1
            if now - self._bucket_t >= 1:
                self.fps = round(self._bucket / (now - self._bucket_t))
                self._bucket, self._bucket_t = 0, now
            e = self.ids.get(aid)
            if e is None:
                e = self.ids[aid] = {"count": 0, "last": now, "period": 0.0, "base": 0.0,
                                     "alert": False, "raw": d, "chg": [now] * len(d)}
                if now > self.quiet_until:
                    event("warn", f"New arbitration ID appeared on the bus: 0x{aid:03X}", aid)
            else:
                dt = now - e["last"]
                if dt < 2:  # ignore gaps (ID stopped / resumed)
                    e["period"] = dt if e["period"] == 0 else e["period"] * 0.95 + dt * 0.05
                    self._ids_check(aid, e, dt)
                if len(d) != len(e["raw"]):
                    e["chg"] = [now] * len(d)
                else:
                    for i, (a, b) in enumerate(zip(d, e["raw"])):
                        if a != b:
                            e["chg"][i] = now
                e["raw"], e["last"] = d, now
            e["count"] += 1
            self.recent.append({"t": round(now - self.started, 3), "id": f"{aid:03X}",
                                "dlc": len(d), "data": d.hex(" ").upper()})
            self.log.append((now, aid, d))
            self._decode(aid, d, now)
            if self.fphase:
                tgt = self.finder[self.fphase].setdefault(aid, {})
                for k, b in enumerate(d):
                    tgt.setdefault(k, set()).add(b)
            r = self.rec
            if r and (not r["ids"] or aid in r["ids"]) and len(r["frames"]) < MAX_REC_FRAMES:
                r["frames"].append((now, aid, d))

    def _ids_check(self, aid, e, dt):
        """Learn each ID's normal period; alert when it arrives far faster."""
        if e["count"] < 60:
            return
        if e["base"] == 0:
            e["base"] = e["period"]
            return
        ratio = e["base"] / e["period"] if e["period"] else 0
        if not e["alert"] and e["count"] > 200 and ratio > 1.7:
            e["alert"] = True
            event("alert", f"IDS: 0x{aid:03X} arriving {ratio:.1f}x faster than normal "
                           f"- possible injection / replay / flooding", aid)
        elif e["alert"] and ratio < 1.3:
            e["alert"] = False
            event("ok", f"IDS: 0x{aid:03X} rate back to normal", aid)
        if not e["alert"]:
            e["base"] = e["base"] * 0.998 + dt * 0.002

    def finder_result(self):
        with self.lock:
            base, act, out = self.finder["base"], self.finder["act"], []
            for aid, bytes_ in act.items():
                for k, vals in bytes_.items():
                    b = base.get(aid, {}).get(k, set())
                    if len(b) == 1 and not vals <= b:
                        new = sorted(vals - b)
                        out.append({"id": f"{aid:03X}", "byte": k, "before": f"{next(iter(b)):02X}",
                                    "after": [f"{x:02X}" for x in new[:8]], "n": len(new)})
            out.sort(key=lambda r: (int(r["id"], 16), r["byte"]))
            return {"phase": self.fphase, "result": out,
                    "base_ids": len(base), "act_ids": len(act)}

    def _decode(self, aid, d, now):
        dec = self.decoded
        if aid == SPEED_ID and len(d) >= SPEED_POS + 2:
            dec["speed"] = ((d[SPEED_POS] << 8) | d[SPEED_POS + 1]) / 100.0
            dec["t_speed"] = now
        elif aid == SIGNAL_ID and len(d) > SIGNAL_POS:
            left, right = bool(d[SIGNAL_POS] & 1), bool(d[SIGNAL_POS] & 2)
            if (left, right) != (dec["left"], dec["right"]):
                mode = {(0, 0): "OFF", (1, 0): "LEFT", (0, 1): "RIGHT", (1, 1): "HAZARD"}[(left, right)]
                event("info", f"Turn signal -> {mode}  (byte {SIGNAL_POS} = {d[SIGNAL_POS]:02X})",
                      aid, "decode")
            dec["left"], dec["right"] = left, right
            dec["t_signal"] = now
        elif aid == DOOR_ID and len(d) > DOOR_POS:
            doors = [bool(d[DOOR_POS] & (1 << i)) for i in range(4)]
            for i, (a, b) in enumerate(zip(dec["doors"], doors)):
                if a != b:
                    event("info", f"Door {DOOR_NAMES[i]} {'LOCKED' if b else 'UNLOCKED'}  "
                                  f"(byte {DOOR_POS} = {d[DOOR_POS]:02X})", aid, "decode")
            dec["doors"] = doors
            dec["t_door"] = now

    def snapshot(self, since=0):
        now = time.time()
        with self.lock:
            ids = []
            for aid, e in sorted(self.ids.items()):
                age = now - e["last"]
                ids.append({
                    "id": f"{aid:03X}", "label": KNOWN_IDS.get(aid, ""), "count": e["count"],
                    "hz": round(1 / e["period"], 1) if e["period"] and age < 2 else 0,
                    "bytes": e["raw"].hex(" ").upper().split(" ") if e["raw"] else [],
                    "age": [round(now - c, 2) for c in e["chg"]], "active": age < 2,
                    "alert": e["alert"],
                })
            dec = self.decoded
            r = self.rec
            rec = ({"active": True, "name": r["name"], "frames": len(r["frames"]),
                    "secs": round(now - r["t0"], 1), "full": len(r["frames"]) >= MAX_REC_FRAMES}
                   if r else {"active": False})
            snap = {
                "channel": CHANNEL, "connected": self.connected, "error": self.error,
                "total": self.total, "fps": self.fps, "uptime": round(now - self.started),
                "ids": ids, "recent": list(self.recent),
                "decoded": {
                    "speed": round(dec["speed"], 1), "left": dec["left"], "right": dec["right"],
                    "doors": dec["doors"], "fresh": now - dec["t_speed"] < 1.5,
                },
                "alerts": sum(1 for e in self.ids.values() if e["alert"]),
                "rec": rec,
            }
        with _ev_lock:
            snap["events"] = [e for e in EVENTS if e["n"] > since][-60:]
        snap["ctl"] = vehicle.status()
        snap["replay"] = replayer.status()
        snap["hints"] = {"speed": f"0x{SPEED_ID:X} bytes {SPEED_POS}-{SPEED_POS + 1}",
                         "signal": f"0x{SIGNAL_ID:X} byte {SIGNAL_POS}",
                         "door": f"0x{DOOR_ID:X} byte {DOOR_POS}"}
        return snap


state = CanState()
stop_event = threading.Event()


def reader():
    while not stop_event.is_set():
        try:
            bus = can.Bus(channel=CHANNEL, interface="socketcan")
        except Exception as exc:
            state.connected, state.error = False, str(exc)
            stop_event.wait(2)
            continue
        state.connected, state.error = True, ""
        try:
            while not stop_event.is_set():
                msg = bus.recv(timeout=0.5)
                if msg is not None:
                    state.add(msg)
        except Exception as exc:
            state.connected, state.error = False, str(exc)
        finally:
            with contextlib.suppress(Exception):
                bus.shutdown()


# ------------------------------------------------------------------ virtual vehicle
class Vehicle:
    """Simulated car. Only these actions can be requested from the browser."""

    HOLD = 0.6  # pedal counts as pressed this long after the last message

    def __init__(self):
        self.lock = threading.Lock()
        self.speed = 0.0
        self.left = self.right = False
        self.door_mask = 0x0F  # bit set = locked (ICSim convention)
        self.t_throttle = self.t_brake = 0.0
        self.thr_level = self.brk_level = 0.0
        self.noise_proc = None
        self.noise_available = bool(shutil.which("canplayer")) and Path(NOISE_LOG).is_file()
        self.door_dirty = True
        self.tx = True          # user switch: controller transmits
        self.paused = False     # set by the replayer

    def levels(self, now):
        thr = self.thr_level if now - self.t_throttle < self.HOLD else 0.0
        brk = self.brk_level if now - self.t_brake < self.HOLD else 0.0
        return thr, brk

    def status(self):
        thr, brk = self.levels(time.time())
        return {"enabled": CONTROLS, "noise": self.noise_proc is not None,
                "noise_available": self.noise_available, "tx": self.tx, "paused": self.paused,
                "throttle": round(thr, 2), "brake": round(brk, 2), "speed": round(self.speed, 1)}

    @staticmethod
    def _level(v):
        try:
            return max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return 0.0

    # -- requests from the browser (validated) ---------------------------------
    def handle(self, m: dict):
        if not CONTROLS or not isinstance(m, dict):
            return
        t, v, now = m.get("t"), m.get("v"), time.time()
        with self.lock:
            if t == "throttle" and self._level(v) > 0:
                self.t_throttle, self.thr_level = now, self._level(v)
            elif t == "brake" and self._level(v) > 0:
                self.t_brake, self.brk_level = now, self._level(v)
            elif t == "signal" and v in ("left", "right", "hazard", "off"):
                self.left, self.right = v in ("left", "hazard"), v in ("right", "hazard")
            elif t == "door" and isinstance(m.get("n"), int) and 0 <= m["n"] < 4:
                bit = 1 << m["n"]
                if v == "lock":
                    self.door_mask |= bit
                elif v == "unlock":
                    self.door_mask &= ~bit
                elif v == "toggle":
                    self.door_mask ^= bit
                self.door_dirty = True
            elif t == "doors" and v in ("lock", "unlock"):
                self.door_mask = 0x0F if v == "lock" else 0
                self.door_dirty = True
            elif t == "tx" and isinstance(v, bool) and v != self.tx:
                self.tx = v
                event("warn" if not v else "ok",
                      "Vehicle controller transmit " + ("ON" if v else "OFF (bus is yours: try cansend)"))
        if t == "noise" and isinstance(v, bool):
            self.set_noise(v)

    def set_noise(self, on: bool):
        state.quiet_until = time.time() + 6
        if on and self.noise_proc is None and self.noise_available:
            self.noise_proc = subprocess.Popen(
                ["canplayer", "-I", NOISE_LOG, "-l", "i", f"{CHANNEL}=can0"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            event("info", "Background traffic ON (ICSim sample log replay)")
        elif not on and self.noise_proc is not None:
            self.noise_proc.terminate()
            self.noise_proc = None
            event("info", "Background traffic OFF")

    # -- physics + frames --------------------------------------------------------
    def step(self, dt, now):
        with self.lock:
            thr, brk = self.levels(now)
            if brk > 0:
                self.speed -= 70 * brk * dt
            elif thr > 0:
                self.speed += 34 * thr * dt * (1 - self.speed / (MAX_KPH + 20))
            else:
                self.speed -= (3 + self.speed * 0.03) * dt
            self.speed = max(0.0, min(MAX_KPH, self.speed))
            return self.speed, (1 if self.left else 0) | (2 if self.right else 0), self.door_mask

    def frames(self, speed, sig, doors):
        kph = int(speed * 100)
        sp = bytearray(SPEED_POS + 2)
        sp[SPEED_POS], sp[SPEED_POS + 1] = (kph >> 8) & 0xFF, kph & 0xFF
        sg = bytearray(SIGNAL_POS + 1)
        sg[SIGNAL_POS] = sig
        dr = bytearray(DOOR_POS + 1)
        dr[DOOR_POS] = doors
        return bytes(sp), bytes(sg), bytes(dr)


vehicle = Vehicle()


def sender():
    if not CONTROLS:
        return
    tick = 0
    while not stop_event.is_set():
        try:
            bus = can.Bus(channel=CHANNEL, interface="socketcan")
        except Exception:
            stop_event.wait(2)
            continue
        last = time.time()
        try:
            while not stop_event.is_set():
                now = time.time()
                speed, sig, doors = vehicle.step(now - last, now)
                last = now
                if vehicle.tx and not vehicle.paused:
                    sp, sg, dr = vehicle.frames(speed, sig, doors)
                    bus.send(can.Message(arbitration_id=SPEED_ID, data=sp, is_extended_id=False))
                    if tick % 2 == 0:
                        bus.send(can.Message(arbitration_id=SIGNAL_ID, data=sg, is_extended_id=False))
                    if tick % 10 == 0 or vehicle.door_dirty:
                        vehicle.door_dirty = False
                        bus.send(can.Message(arbitration_id=DOOR_ID, data=dr, is_extended_id=False))
                tick += 1
                stop_event.wait(max(0.0, 0.05 - (time.time() - now)))
        except Exception:
            stop_event.wait(1)
        finally:
            with contextlib.suppress(Exception):
                bus.shutdown()


# --------------------------------------------------------------- recordings + replay
def rec_path(name, ext="log"):
    if not NAME_RE.match(name or ""):
        raise HTTPException(400, "name must be 1-40 chars: letters, digits, - or _")
    return REC_DIR / f"{name}.{ext}"


def unique_name(name):
    base, n = name, 2
    while rec_path(name).exists():
        name = f"{base[:36]}-{n}"
        n += 1
    return name


def save_recording(name, frames):
    """Write candump -L log + metadata sidecar."""
    name = unique_name(name)
    with open(rec_path(name), "w") as f:
        for t, aid, d in frames:
            f.write(f"({t:.6f}) {CHANNEL} {aid:03X}#{d.hex().upper()}\n")
    counts = {}
    for _, aid, _ in frames:
        counts[f"{aid:03X}"] = counts.get(f"{aid:03X}", 0) + 1
    meta = {"name": name, "frames": len(frames), "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "duration": round(frames[-1][0] - frames[0][0], 2) if frames else 0,
            "ids": dict(sorted(counts.items(), key=lambda kv: int(kv[0], 16)))}
    rec_path(name, "json").write_text(json.dumps(meta))
    return meta


def load_recording(name):
    frames = []
    with open(rec_path(name)) as f:
        for line in f:
            m = LINE_RE.match(line.strip())
            if m:
                frames.append((float(m[1]), int(m[2], 16), bytes.fromhex(m[3])))
                if len(frames) >= MAX_REC_FRAMES:
                    break
    return frames


class Replayer:
    def __init__(self):
        self.lock = threading.Lock()
        self.thread = None
        self.stop_ev = threading.Event()
        self.st = {"active": False}

    def status(self):
        return dict(self.st)

    def start(self, name, ids, speed, loop, pause_ctl):
        frames = load_recording(name)
        if ids:
            frames = [f for f in frames if f"{f[1]:03X}" in ids]
        if not frames:
            raise HTTPException(400, "nothing to replay (empty recording or ID filter)")
        self.stop()
        self.stop_ev = threading.Event()
        self.st = {"active": True, "name": name, "sent": 0, "total": len(frames), "progress": 0.0,
                   "loop": loop, "speed": speed, "ids": sorted(ids) if ids else [], "pass": 1,
                   "pause_ctl": pause_ctl}
        self.thread = threading.Thread(target=self._run, args=(frames, speed, loop, pause_ctl,
                                                                self.stop_ev), daemon=True)
        self.thread.start()
        what = ", ".join(sorted(ids)) if ids else "all IDs"
        event("warn", f"REPLAY started: '{name}' ({len(frames)} frames, {what}, {speed}x"
                      f"{', loop' if loop else ''}{', controller paused' if pause_ctl else ''})")

    def stop(self):
        if self.thread and self.thread.is_alive():
            self.stop_ev.set()
            self.thread.join(timeout=2)

    def _run(self, frames, speed, loop, pause_ctl, stop_ev):
        try:
            bus = can.Bus(channel=CHANNEL, interface="socketcan")
        except Exception as exc:
            self.st = {"active": False, "error": str(exc)}
            return
        if pause_ctl:
            vehicle.paused = True
        sent, n = 0, len(frames)
        try:
            while not stop_ev.is_set():
                t0, start = frames[0][0], time.time()
                for i, (t, aid, d) in enumerate(frames):
                    delay = start + (t - t0) / speed - time.time()
                    if delay > 0.002 and stop_ev.wait(delay):
                        break
                    bus.send(can.Message(arbitration_id=aid, data=d, is_extended_id=aid > 0x7FF))
                    sent += 1
                    if i % 50 == 0 or i == n - 1:
                        self.st.update(sent=sent, progress=round((i + 1) / n, 3))
                if not loop or stop_ev.is_set():
                    break
                self.st["pass"] = self.st.get("pass", 1) + 1
        except Exception as exc:
            event("alert", f"Replay error: {exc}")
        finally:
            vehicle.paused = False
            with contextlib.suppress(Exception):
                bus.shutdown()
            self.st.update(active=False, sent=sent)
            event("ok", f"REPLAY finished: {sent} frames sent" + (" (stopped)" if stop_ev.is_set() else ""))


replayer = Replayer()


# --------------------------------------------------------------------------- web app
@contextlib.asynccontextmanager
async def lifespan(_app):
    for fn in (reader, sender):
        threading.Thread(target=fn, daemon=True).start()
    event("ok", f"Gamkers lab online - listening on {CHANNEL}")
    vehicle.set_noise(True)
    yield
    stop_event.set()
    replayer.stop()
    vehicle.set_noise(False)


app = FastAPI(title="Gamkers Automotive Lab", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


def need_controls():
    if not CONTROLS:
        raise HTTPException(403, "dashboard is read-only (CONTROLS=0)")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


@app.get("/api/state")
def api_state():
    return state.snapshot()


@app.post("/api/reset")
def api_reset():
    state.reset()
    return {"ok": True}


@app.post("/api/finder/{phase}")
def api_finder(phase: str):
    """Signal finder: record a baseline, then an action, and diff them."""
    if phase in ("base", "act"):
        with state.lock:
            state.finder[phase] = {}
            state.fphase = phase
    elif phase == "stop":
        with state.lock:
            state.fphase = None
    elif phase == "clear":
        with state.lock:
            state.fphase, state.finder = None, {"base": {}, "act": {}}
    return state.finder_result()


@app.get("/api/finder")
def api_finder_get():
    return state.finder_result()


@app.get("/api/log.txt", response_class=PlainTextResponse)
def api_log():
    """Last frames seen, in `candump -L` format (usable with canplayer)."""
    with state.lock:
        rows = list(state.log)
    return "".join(f"({t:.6f}) {CHANNEL} {i:03X}#{d.hex().upper()}\n" for t, i, d in rows)


# -- capture ---------------------------------------------------------------------
@app.post("/api/rec/start")
async def api_rec_start(req: Request):
    body = await req.json() if (await req.body()) else {}
    name = (body.get("name") or time.strftime("capture-%H%M%S")).strip()
    rec_path(name)  # validate
    ids = {int(x, 16) for x in body.get("ids") or [] if re.fullmatch(r"[0-9A-Fa-f]{1,8}", str(x))}
    with state.lock:
        if state.rec:
            raise HTTPException(409, "already recording")
        state.rec = {"name": name, "ids": ids, "frames": [], "t0": time.time()}
    event("warn", f"REC started: '{name}'" + (f" (IDs {', '.join(f'{i:03X}' for i in sorted(ids))})" if ids else ""))
    return {"ok": True, "name": name}


@app.post("/api/rec/stop")
def api_rec_stop():
    with state.lock:
        r, state.rec = state.rec, None
    if not r:
        raise HTTPException(409, "not recording")
    if not r["frames"]:
        event("warn", f"REC '{r['name']}' discarded: no frames captured")
        return {"ok": False, "reason": "no frames captured"}
    meta = save_recording(r["name"], r["frames"])
    event("ok", f"REC saved: '{meta['name']}' - {meta['frames']} frames, {meta['duration']} s, "
                f"{len(meta['ids'])} IDs")
    return meta


@app.get("/api/rec")
def api_rec_list():
    out = []
    for p in sorted(REC_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        with contextlib.suppress(Exception):
            out.append(json.loads(p.read_text()))
    return out


@app.get("/api/rec/{name}.log")
def api_rec_download(name: str):
    p = rec_path(name)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="text/plain", filename=f"{name}.log")


@app.delete("/api/rec/{name}")
def api_rec_delete(name: str):
    p = rec_path(name)
    if not p.exists():
        raise HTTPException(404)
    p.unlink()
    rec_path(name, "json").unlink(missing_ok=True)
    event("info", f"Recording '{name}' deleted")
    return {"ok": True}


@app.post("/api/rec/upload")
async def api_rec_upload(req: Request, name: str):
    rec_path(name)
    body = await req.body()
    if len(body) > MAX_UPLOAD:
        raise HTTPException(413, "file too large")
    frames = []
    for line in body.decode("utf-8", "replace").splitlines():
        m = LINE_RE.match(line.strip())
        if m:
            frames.append((float(m[1]), int(m[2], 16), bytes.fromhex(m[3])))
            if len(frames) >= MAX_REC_FRAMES:
                break
    if not frames:
        raise HTTPException(400, "no candump -L frames found in file")
    meta = save_recording(name, frames)
    event("ok", f"Imported '{meta['name']}' - {meta['frames']} frames")
    return meta


# -- replay ----------------------------------------------------------------------
@app.post("/api/replay")
async def api_replay(req: Request):
    need_controls()
    b = await req.json()
    name = str(b.get("name", ""))
    if not rec_path(name).exists():
        raise HTTPException(404, "recording not found")
    ids = {str(x).upper().lstrip("0").rjust(3, "0") for x in b.get("ids") or []
           if re.fullmatch(r"[0-9A-Fa-f]{1,8}", str(x))}
    speed = max(0.1, min(8.0, float(b.get("speed", 1))))
    replayer.start(name, ids, speed, bool(b.get("loop")), bool(b.get("pause_ctl", True)))
    return replayer.status()


@app.post("/api/replay/stop")
def api_replay_stop():
    replayer.stop()
    return replayer.status()


# -- live socket ---------------------------------------------------------------
@app.websocket("/ws")
async def ws(sock: WebSocket):
    await sock.accept()
    seen = {"n": 0}

    async def push():
        while True:
            snap = state.snapshot(seen["n"])
            if snap["events"]:
                seen["n"] = snap["events"][-1]["n"]
            await sock.send_json(snap)
            await asyncio.sleep(1 / PUSH_HZ)

    task = asyncio.create_task(push())
    try:
        while True:
            try:
                vehicle.handle(json.loads(await sock.receive_text()))
            except json.JSONDecodeError:
                pass
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        task.cancel()
