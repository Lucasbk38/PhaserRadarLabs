#!/usr/bin/env python3
"""Radar (web_scan) -> ZR30 camera bridge. Runs on the Mac, standard library only.

Reads the detections the web_scan server streams (SSE, /api/stream), keeps one target and
sends it to the PC that drives the ZR30 camera: UDP, one JSON per datagram, port 5005,
{"r": m, "theta": deg from the zenith, "unite": "deg", "t": unix s, ...} (spec: "Interface
radar (Mac) -> camera ZR30"). Send only, no reply expected.

Two routes pick the target, according to the "fin_balayage" setting the server reports (config event,
polled every 2 s because switching it alone does not republish "config"):
  fin_balayage false:  the Tracker (strongest detection of the last sweep, angle refined here)
  fin_balayage true:   the "cibles" event (end-of-sweep step: ghosts removed, fine angle): target =
                       sources[choix] with r and a_fin. choix null = nothing sent (the Tracker would follow
                       ghosts). The last target is re-sent at --rate between two sweeps, until it is older
                       than --cibles-age s or after --cibles-miss sweeps without a choice.
Both routes go through the same conversion (to_message: --sign, --offset, --axis, --elevation, theta 0..115).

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
import threading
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


class Sender:
    """Angle -> camera message (to_message) -> UDP. sock only needs sendto(bytes, (ip, port)): tests inject a fake."""

    def __init__(self, a: argparse.Namespace, sock, dest: tuple[str, int], log=print):
        self.a, self.sock, self.dest, self.log = a, sock, dest, log
        self.t_resolve = time.monotonic() if not a.dry_run else 0.0
        self.n_sent = self.n_out = 0
        self.t_rate = time.monotonic()

    def send(self, r: float, angle: float, now: float, extra: str) -> bool:
        """Convert (r m, radar angle deg > 0 left) and send. False when outside the camera range or on a send error."""
        a = self.a
        msg = to_message(r, angle, a)
        if msg is None:
            self.n_out += 1
            if self.n_out % 20 == 1:
                self.log(f"cible hors du champ de la caméra (angle radar {angle:.1f}°), non envoyée")
            return False
        line = json.dumps(msg)
        if not a.dry_run:
            if now - self.t_resolve > 30.0:  # the PC is on DHCP: follow an address change
                self.t_resolve = now
                try:
                    new = resolve(a.pc, a.port)
                    if new != self.dest:
                        self.log(f"{a.pc} : nouvelle adresse {new[0]}")
                        self.dest = new
                except OSError:
                    pass  # keep the last known address
            try:
                self.sock.sendto(line.encode("utf-8"), self.dest)
            except OSError as e:
                self.log(f"envoi vers {self.dest[0]} impossible : {e}")
                return False
        self.n_sent += 1
        if now - self.t_rate >= 2.0 or self.n_sent == 1:
            side = "gauche" if angle > 0 else "droite" if angle < 0 else "centre"
            self.log(f"{line}  (radar {angle:+.1f}° {side}, {extra})")
            self.t_rate = now
        return True


class Router:
    """Chooses the route from the radar's fin_balayage setting and turns SSE events into camera messages."""

    def __init__(self, a: argparse.Namespace, sender: Sender, log=print):
        self.a, self.sender, self.log = a, sender, log
        self.tracker = Tracker(a.gate_m, a.gate_deg, a.keep_db, max_age=30.0)
        self.n_angles, self.last_send = 61, 0.0
        self.fin: bool | None = None      # None until the first config; True = "cibles" route
        self.pending_fin: bool | None = None  # set by the polling thread, applied by handle()
        self.last_cible: tuple[float, float, float, str] | None = None  # (r, a_fin, t received, text)
        self.miss = 0                     # consecutive sweeps without a choice
        self.avert: str | None = None

    def set_fin(self, on: bool) -> None:
        on = bool(on)
        if on == self.fin:
            return
        self.fin = on
        self.tracker.reset()
        self.last_cible, self.miss = None, 0
        self.log("voie cibles (fin de balayage : fantômes écartés, angle fin)" if on else
                 "voie Tracker (détection la plus forte du balayage)")

    def _rate_ok(self, now: float) -> bool:
        return now - self.last_send >= 1.0 / self.a.rate

    def _send_cible(self, now: float) -> None:
        r, ang, _, txt = self.last_cible
        self.last_send = now
        self.sender.send(r, ang, now, txt)

    def _on_cibles(self, data: dict, now: float) -> None:
        av = data.get("avert")
        if av != self.avert:
            self.avert = av
            if av:
                self.log(f"fin de balayage : {av}")
        sources = data.get("sources") or []
        choix = data.get("choix")
        src = sources[choix] if isinstance(choix, int) and not isinstance(choix, bool) and 0 <= choix < len(sources) else None
        r, ang = (src.get("r"), src.get("a_fin")) if isinstance(src, dict) else (None, None)
        if not isinstance(r, (int, float)) or not isinstance(ang, (int, float)):
            # no choice: send nothing new (never fall back to the Tracker: it would follow ghosts)
            self.miss += 1
            if self.miss >= self.a.cibles_miss and self.last_cible is not None:
                self.last_cible = None
                self.log(f"fin de balayage : aucune cible choisie depuis {self.miss} balayages, envoi arrêté")
            return
        snr = src.get("snr")
        txt = f"fin de balayage, snr {snr:.0f} dB" if isinstance(snr, (int, float)) else "fin de balayage"
        self.miss = 0
        self.last_cible = (float(r), float(ang), now, txt)
        if self._rate_ok(now):
            self._send_cible(now)

    def handle(self, event: str, data: dict, now: float) -> None:
        if self.pending_fin is not None:
            want, self.pending_fin = self.pending_fin, None
            self.set_fin(want)
        if event == "config":
            self.set_fin(bool((data.get("settings") or {}).get("fin_balayage")))
            self.tracker.reset()  # new grid / settings: old detections no longer comparable
            return
        if event == "sweep":
            self.n_angles = int(data.get("n_angles") or self.n_angles)
            return
        if self.fin:
            if event == "cibles":
                self._on_cibles(data, now)
            if self.last_cible is not None and self._rate_ok(now):  # re-send between two sweeps (any event ticks)
                if now - self.last_cible[2] > self.a.cibles_age:
                    self.last_cible = None
                    self.log(f"fin de balayage : cible vieille de plus de {self.a.cibles_age:g} s, envoi arrêté")
                else:
                    self._send_cible(now)
            return
        if event != "step":
            return
        self.tracker.add(now, data, 1 if data.get("stare") else self.n_angles)
        if not self._rate_ok(now):
            return
        best = self.tracker.best()
        if best is None:
            return
        self.last_send = now
        self.sender.send(best[0], best[1], now, f"{best[2]:.0f} dB")


def poll_fin(base: str, router: Router, period: float, stop: threading.Event) -> None:
    """Switching fin_balayage alone republishes "status", not "config": ask /api/config now and then."""
    while not stop.wait(period):
        try:
            with urllib.request.urlopen(base + "/api/config", timeout=3) as resp:
                router.pending_fin = bool((json.loads(resp.read()).get("settings") or {}).get("fin_balayage"))
        except (OSError, ValueError):
            pass  # radar unreachable: keep the current route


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
    ap.add_argument("--cibles-age", type=float, default=6.0, help='"cibles" route: stop re-sending a target older than this (s); use ~1.3 x sweep time if sweeps last longer')
    ap.add_argument("--cibles-miss", type=int, default=2, help='"cibles" route: forget the target after this many sweeps without a choice')
    ap.add_argument("--config-poll", type=float, default=2.0, help="seconds between two reads of the radar's fin_balayage setting")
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
    if not a.dry_run:
        try:
            dest = resolve(a.pc, a.port)
        except OSError as e:
            raise SystemExit(f"PC {a.pc} introuvable ({e}) : même réseau ? sinon --pc <IP>")
    sender = Sender(a, sock, dest, log=lambda s: print(s, flush=True))
    router = Router(a, sender, log=lambda s: print(s, flush=True))
    t_end = (time.monotonic() + a.run_for) if a.run_for else None
    print(f"{base}/api/stream -> {'(dry run)' if a.dry_run else f'{a.pc} ({dest[0]}):{a.port}'}  axe {a.axis}", flush=True)
    stop = threading.Event()
    threading.Thread(target=poll_fin, args=(base, router, a.config_poll, stop), daemon=True).start()
    try:
        for event, data in sse_events(base + "/api/stream", t_end):
            router.handle(event, data, time.monotonic())
    finally:
        stop.set()
    print(f"{sender.n_sent} messages envoyés", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
