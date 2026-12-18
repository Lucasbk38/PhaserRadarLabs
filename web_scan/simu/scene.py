"""Scene of the simulator: static scatterers (ground, tree line, fixed points) and movers (drone, person, bird),
read from a JSON scenario (web_scan/scenarios/*.json). Gives the ground truth at any time.

Frame: radar at the origin, x straight ahead, y to the LEFT, z up (repository convention: angle > 0 = left).
The ground is the plane z = -radar_height_m. Ranges are slant ranges, the radar's own measure.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


def _cart(r: float, az_deg: float, alt: float, h: float) -> np.ndarray:
    """Ground range r (m), azimuth (deg, > 0 left), altitude above the ground (m) -> radar frame."""
    a = np.radians(az_deg)
    return np.array([r * np.cos(a), r * np.sin(a), alt - h])


@dataclass
class Static:
    """All static scatterers as arrays (one entry per scatterer)."""

    R: np.ndarray       # slant range (m)
    az: np.ndarray      # deg, > 0 left
    el: np.ndarray      # deg, > 0 up
    rcs: np.ndarray     # m^2 (already random: exponential draw around the mean)
    jitter: np.ndarray  # rad, std of the phase jitter per capture (wind: grass, leaves)
    ac: np.ndarray = field(default_factory=lambda: np.zeros(0))  # power fraction that moves (wind), 0..1
    ac_v: np.ndarray = field(default_factory=lambda: np.zeros(0))  # speed scale of that part (m/s, Laplace)
    kind: list[str] = field(default_factory=list)


@dataclass
class Mover:
    name: str
    kind: str              # "drone", "person", "bird", ...
    rcs: float             # mean RCS (m^2)
    tau: float             # RCS decorrelation time (s): a new exponential draw every tau (Swerling 1-like)
    t: np.ndarray          # waypoint times (s)
    p: np.ndarray          # waypoint positions (n, 3) in the radar frame
    loop: bool = False
    jitter_m: float = 0.0  # random position jitter (bird: erratic path)

    def pos(self, t: float) -> np.ndarray:
        if self.loop and len(self.t) > 1:
            t = self.t[0] + (t - self.t[0]) % (self.t[-1] - self.t[0])
        return np.array([np.interp(t, self.t, self.p[:, k]) for k in range(3)])


class Scene:
    def __init__(self, cfg: dict, seed: int | None = None):
        self.cfg = cfg
        self.name = cfg.get("name", "?")
        self.duration = float(cfg.get("duration_s", 60))
        self.h = float(cfg.get("radar_height_m", 1.5))
        self.rng = np.random.default_rng(cfg.get("seed", 1) if seed is None else seed)
        self.static = self._build_static(cfg)
        self.movers = [self._mover(m) for m in cfg.get("movers", [])]
        self._rcs_draw: dict[tuple[int, int], float] = {}

    @classmethod
    def load(cls, path: str | Path, seed: int | None = None) -> "Scene":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), seed)

    # ------------------------------------------------------------ static scatterers
    def _build_static(self, cfg: dict) -> Static:
        R, az, el, rcs, jit, kind, ac, acv = [], [], [], [], [], [], [], []
        rng, h = self.rng, self.h

        def add(p: np.ndarray, sigma: np.ndarray, jitter_deg: float, k: str, ac_db: float = -99, ac_v: float = 0.1) -> None:
            rr = np.linalg.norm(p, axis=1)
            R.append(rr)
            az.append(np.degrees(np.arctan2(p[:, 1], p[:, 0])))
            el.append(np.degrees(np.arcsin(p[:, 2] / rr)))
            rcs.append(sigma)
            jit.append(np.full(len(rr), np.radians(jitter_deg)))
            ac.append(np.full(len(rr), min(1.0, 10 ** (ac_db / 10))))
            acv.append(np.full(len(rr), ac_v))
            kind.extend([k] * len(rr))

        g = cfg.get("ground")
        if g:  # constant-gamma ground: sigma0 = gamma * sin(grazing), area-weighted random scatterers
            r0, r1 = float(g.get("r_min", 2)), float(g.get("r_max", 130))
            a0, a1 = g.get("az", [-45, 45])
            span = np.radians(a1 - a0)
            area = span * (r1**2 - r0**2) / 2
            n = int(min(float(g.get("density_per_m2", 0.3)) * area, float(g.get("max_scatterers", 4000))))
            rho = np.sqrt(rng.uniform(r0**2, r1**2, n))  # uniform over the area
            a = rng.uniform(a0, a1, n)
            p = np.stack([rho * np.cos(np.radians(a)), rho * np.sin(np.radians(a)), np.full(n, -h)], 1)
            gamma = 10 ** (float(g.get("gamma_db", -15)) / 10)
            sigma = gamma * np.sin(np.arctan2(h, rho)) * area / n * rng.exponential(1, n)
            add(p, sigma, float(g.get("jitter_deg", 5)), "sol", float(g.get("ac_db", -25)), float(g.get("ac_v", 0.05)))

        for ln in cfg.get("lines", []):  # tree line / hedge / wall: a band of scatterers at some range
            r0, depth = float(ln["r"]), float(ln.get("depth", 5))
            a0, a1 = ln.get("az", [-45, 45])
            hgt = float(ln.get("height", 10))
            arc = np.radians(a1 - a0) * (r0 + depth / 2)
            n = max(1, int(float(ln.get("per_m", 4)) * arc))
            rho = rng.uniform(r0, r0 + depth, n)
            a = rng.uniform(a0, a1, n)
            z = rng.uniform(0, hgt, n) - h
            p = np.stack([rho * np.cos(np.radians(a)), rho * np.sin(np.radians(a)), z], 1)
            sigma = float(ln.get("rcs_per_m", 0.5)) * arc / n * rng.exponential(1, n)
            add(p, sigma, float(ln.get("jitter_deg", 40)), ln.get("kind", "lisiere"), float(ln.get("ac_db", -12)),
                float(ln.get("ac_v", 0.15)))

        for pt in cfg.get("points", []):  # discrete fixed objects (post, car, corner reflector)
            p = _cart(float(pt["r"]), float(pt.get("az", 0)), float(pt.get("alt", self.h)), h)[None, :]
            add(p, np.array([float(pt["rcs"])]), float(pt.get("jitter_deg", 1)), pt.get("kind", "point"))

        if not R:
            return Static(np.zeros(0), np.zeros(0), np.zeros(0), np.zeros(0), np.zeros(0), kind=[], ac=np.zeros(0), ac_v=np.zeros(0))
        return Static(np.concatenate(R), np.concatenate(az), np.concatenate(el), np.concatenate(rcs),
                      np.concatenate(jit), kind=kind, ac=np.concatenate(ac), ac_v=np.concatenate(acv))

    # ------------------------------------------------------------ movers
    def _mover(self, m: dict) -> Mover:
        """path: [[t, ground range, az, altitude], ...] (altitude above the ground)."""
        path = np.asarray(m["path"], float)
        p = np.stack([_cart(r, a, alt, self.h) for _, r, a, alt in path])
        return Mover(m.get("name", m.get("kind", "?")), m.get("kind", "drone"), float(m.get("rcs", 0.02)),
                     float(m.get("rcs_tau_s", 0.2)), path[:, 0], p, bool(m.get("loop", False)),
                     float(m.get("jitter_m", 0.0)))

    def _rcs(self, k: int, m: Mover, t: float) -> float:
        if m.tau <= 0:
            return m.rcs
        key = (k, int(np.floor(t / m.tau)))
        v = self._rcs_draw.get(key)
        if v is None:
            if len(self._rcs_draw) > 100000:
                self._rcs_draw.clear()
            v = self._rcs_draw[key] = m.rcs * float(self.rng.exponential(1))
        return v

    def movers_at(self, t: float, dt: float = 0.01) -> list[dict[str, Any]]:
        """State of every mover at t: slant range R, az, el (deg), radial speed vr (m/s, > 0 away), rcs now."""
        out = []
        for k, m in enumerate(self.movers):
            p0, p1 = m.pos(t), m.pos(t + dt)
            if m.jitter_m > 0:  # erratic (bird) or drifting (hovering drone): smooth pseudo-random offset

                def off(tt: float, ph: float = k * 7.31, a: float = m.jitter_m) -> np.ndarray:
                    return a * np.array([np.sin(1.3 * tt + ph), np.sin(1.7 * tt + 2 * ph), 0.3 * np.sin(2.1 * tt)])

                p0, p1 = p0 + off(t), p1 + off(t + dt)  # the drift moves: it has a radial speed (Doppler)
            r0, r1 = float(np.linalg.norm(p0)), float(np.linalg.norm(p1))
            if r0 < 0.5 or t > m.t[-1] and not m.loop:
                continue  # landed / out of the scenario
            out.append({"name": m.name, "kind": m.kind, "R": r0, "az": float(np.degrees(np.arctan2(p0[1], p0[0]))),
                        "el": float(np.degrees(np.arcsin(p0[2] / r0))), "vr": (r1 - r0) / dt,
                        "rcs": self._rcs(k, m, t), "t0": float(m.t[0])})
        return [o for o in out if t >= o.pop("t0")]
