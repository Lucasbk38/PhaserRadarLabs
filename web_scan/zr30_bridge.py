#!/usr/bin/env python3
"""Radar (web_scan) -> ZR30 camera bridge. Runs on the Mac, standard library only.

Reads the detections the web_scan server streams (SSE, /api/stream), keeps one target and
sends it to the PC that drives the ZR30 camera: UDP, one JSON per datagram, port 5005,
{"r": m, "theta": deg from the zenith, "unite": "deg", "t": unix s, ...} (spec: "Interface
radar (Mac) -> camera ZR30"). Send only, no reply expected.

The Phaser is a 1-D array: it measures r and ONE angle. Radar angles use the trigonometric
frame seen from above, like the camera: 0 = straight ahead, > 0 = LEFT. --axis says which:
  azimuth (default):   the array scans horizontally: phi = offset + sign*angle (camera phi,
                       > 0 = left) and theta = 90 - --elevation (90 = horizon, camera convention:
                       theta is measured from the zenith, so "straight ahead" is theta 90, phi 0)
  elevation:           the array scans vertically: theta = 90 - (offset + sign*angle), no phi
The radar is assumed to sit at the camera (no position offset): mount them close together.

  python3 web_scan/zr30_bridge.py                       # PC FOND015.local, config "drone"
  python3 web_scan/zr30_bridge.py --pc 192.168.219.46 --dry-run   # an IP works too; print, send nothing
"""
from __future__ import annotations

import argparse
import json
import socket
import time
import urllib.request
from collections import deque

THETA_MAX = 115.0  # camera mounted upside down: elevation -25..+90 deg


def post_json(url: str, body: dict) -> dict:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read() or b"{}")


def sse_events(url: str, deadline: float | None = None):
    """(event, data dict) from a server-sent-events stream; reconnects, until the deadline (monotonic)."""
    while deadline is None or time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                event, data = "message", []
                for raw in resp:  # the server sends a keepalive every 10 s
                    if deadline is not None and time.monotonic() >= deadline:
                        return
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if not line:
                        if data:
                            try:
                                yield event, json.loads("\n".join(data))
                            except ValueError:
                                pass
                        event, data = "message", []
                    elif line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        data.append(line[5:].strip())
        except OSError as e:  # server restarted, Wi-Fi hiccup...
            print(f"flux radar coupé ({e}), nouvel essai dans 2 s", flush=True)
            time.sleep(2)


class Tracker:
    """Strongest detection over the last sweep, with a preference for the current track."""

    def __init__(self, gate_m: float, gate_deg: float, keep_db: float, max_age: float):
        self.gate_m, self.gate_deg, self.keep_db, self.max_age = gate_m, gate_deg, keep_db, max_age
        self.window: deque = deque()  # (t, i, angle, [(r, db), ...]) one entry per step
        self.track: tuple[float, float] | None = None  # (r, angle)

    def reset(self) -> None:
        self.window.clear()
        self.track = None

    def add(self, t: float, step: dict, n_angles: int) -> None:
        i = step.get("i")
        self.window = deque(e for e in self.window if e[1] != i and t - e[0] <= self.max_age)
        self.window.append((t, i, float(step["angle"]), [(d["r"], d["db"]) for d in step.get("detections") or []]))
        while len(self.window) > max(n_angles, 1):
            self.window.popleft()

    def best(self) -> tuple[float, float, float] | None:
        """(r m, angle deg, level dB) of the target to follow, or None."""
        dets = [(r, a, db) for _, _, a, ds in self.window for r, db in ds]
        if not dets:
            self.track = None
            return None
        top = max(dets, key=lambda d: d[2])
        if self.track is not None:  # stay on the followed target unless something much stronger shows up
            near = [d for d in dets if abs(d[0] - self.track[0]) <= self.gate_m and abs(d[1] - self.track[1]) <= self.gate_deg]
            if near:
                cand = max(near, key=lambda d: d[2])
                if cand[2] >= top[2] - self.keep_db:
                    top = cand
        r0, a0, db0 = top
        # sub-step angle: power-weighted mean of the same echo seen on the neighbouring beams
        same = [(a, 10 ** (db / 10)) for r, a, db in dets if abs(r - r0) <= 0.3 and abs(a - a0) <= 6.0]
        w = sum(p for _, p in same)
        angle = sum(a * p for a, p in same) / w if w > 0 else a0
        self.track = (r0, angle)
        return r0, angle, db0


def to_message(r: float, angle: float, a: argparse.Namespace) -> dict | None:
    ang = a.offset + a.sign * angle
    if a.axis == "elevation":
        theta, phi = 90.0 - ang, None
    else:
        theta, phi = 90.0 - a.elevation, ang
    if not 0.0 <= theta <= THETA_MAX:
        return None
    msg = {"r": round(r, 2), "theta": round(theta, 2), "unite": "deg", "t": round(time.time(), 3)}
    if phi is not None:
        msg["phi"] = round(phi, 2)
    if a.taille is not None:
        msg["taille"] = a.taille
    return msg


def resolve(host: str, port: int) -> tuple[str, int]:
    """Host name (FOND015.local via mDNS/Bonjour, or a plain IP) -> (IPv4, port), once:
    sendto() with a name would redo the lookup for every datagram."""
    addr = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0][4]
    return str(addr[0]), int(addr[1])


def main() -> None:
    ap = argparse.ArgumentParser(description="radar web_scan -> camera ZR30 (UDP JSON)")
    ap.add_argument("--pc", default="FOND015.local", help="Windows PC driving the camera: name (.local) or IPv4")
    ap.add_argument("--port", type=int, default=5005)
    ap.add_argument("--radar", default="http://phaser.local:8080", help="web_scan server URL")
    ap.add_argument("--config", default="drone", help='named radar configuration loaded at start ("" = keep the current one)')
    ap.add_argument("--axis", choices=["azimuth", "elevation"], default="azimuth", help="what the radar scan angle is (azimuth: radar scans left/right)")
    ap.add_argument("--sign", type=float, choices=[1.0, -1.0], default=1.0, help="-1 if the angle is mirrored by the mount")
    ap.add_argument("--offset", type=float, default=0.0, help="deg added to the radar angle (tilt of the radar axis)")
    ap.add_argument("--elevation", type=float, default=0.0, help="azimuth mode: elevation sent (deg above the horizon)")
    ap.add_argument("--taille", type=float, default=None, help="object size in m (camera zoom), default: PC's 0.5")
    ap.add_argument("--rate", type=float, default=5.0, help="max messages per second (spec: 2..10)")
    ap.add_argument("--gate-m", type=float, default=1.0, help="track gate in range")
    ap.add_argument("--gate-deg", type=float, default=10.0, help="track gate in angle")
    ap.add_argument("--keep-db", type=float, default=6.0, help="keep the track unless another echo is this much stronger")
    ap.add_argument("--dry-run", action="store_true", help="print the messages, send nothing")
    ap.add_argument("--run-for", type=float, default=0, help="stop after this many seconds (tests)")
    a = ap.parse_args()

    base = a.radar.rstrip("/")
    if a.config:
        res = post_json(base + "/api/configs", {"action": "load", "name": a.config})
        if res.get("error"):
            raise SystemExit(f"radar : {res['error']}")
        print(f"radar : configuration « {a.config} » chargée", flush=True)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dest: tuple[str, int] = ("", a.port)
    t_resolve = 0.0
    if not a.dry_run:
        try:
            dest = resolve(a.pc, a.port)
        except OSError as e:
            raise SystemExit(f"PC {a.pc} introuvable ({e}) : même réseau ? sinon --pc <IP>")
        t_resolve = time.monotonic()
    tracker = Tracker(a.gate_m, a.gate_deg, a.keep_db, max_age=30.0)
    n_angles, last_send, t_end = 61, 0.0, (time.monotonic() + a.run_for) if a.run_for else None
    n_sent, n_out, t_rate = 0, 0, time.monotonic()
    print(f"{base}/api/stream -> {'(dry run)' if a.dry_run else f'{a.pc} ({dest[0]}):{a.port}'}  axe {a.axis}", flush=True)
    for event, data in sse_events(base + "/api/stream", t_end):
        now = time.monotonic()
        if event == "config":
            tracker.reset()  # new grid / settings: old detections no longer comparable
            continue
        if event == "sweep":
            n_angles = int(data.get("n_angles") or n_angles)
            continue
        if event != "step":
            continue
        tracker.add(now, data, 1 if data.get("stare") else n_angles)
        if now - last_send < 1.0 / a.rate:
            continue
        best = tracker.best()
        if best is None:
            continue
        msg = to_message(best[0], best[1], a)
        last_send = now
        if msg is None:
            n_out += 1
            if n_out % 20 == 1:
                print(f"cible hors du champ de la caméra (angle radar {best[1]:.1f}°), non envoyée", flush=True)
            continue
        line = json.dumps(msg)
        if not a.dry_run:
            if now - t_resolve > 30.0:  # the PC is on DHCP: follow an address change
                t_resolve = now
                try:
                    new = resolve(a.pc, a.port)
                    if new != dest:
                        print(f"{a.pc} : nouvelle adresse {new[0]}", flush=True)
                        dest = new
                except OSError:
                    pass  # keep the last known address
            try:
                sock.sendto(line.encode("utf-8"), dest)
            except OSError as e:
                print(f"envoi vers {dest[0]} impossible : {e}", flush=True)
                continue
        n_sent += 1
        if now - t_rate >= 2.0 or n_sent == 1:
            print(f"{line}  (radar {best[1]:+.1f}° {'gauche' if best[1] > 0 else 'droite' if best[1] < 0 else 'centre'}, {best[2]:.0f} dB)", flush=True)
            t_rate = now
    print(f"{n_sent} messages envoyés", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
