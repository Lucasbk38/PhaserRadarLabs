#!/usr/bin/env python3
"""Detection bench: runs the real server.Scanner (no web page) on a simulated scene (radar/sources/simu, scenarios
in radar/scenarios), compares its events with the ground truth and prints scores. Faster than real time
(virtual clock: the scene moves by the real duration of each capture).

    python radar/outils/banc.py radar/scenarios/clairiere_approche.json
    python radar/outils/banc.py SCEN.json --config "cornet 90 m" --set cfar_bias=8 --set cfar_smooth=9
    python radar/outils/banc.py SCEN.json --grid cfar_bias=6,8,10,12 --grid cfar_smooth=5,9 --jobs 6
    python radar/outils/banc.py SCEN.json --set-scene radar.snr_ref_db=45     (scene parameter, dotted path)

Scores (after --warmup sweeps):
- Pd: fraction of sweeps where a detection falls on the drone (|dr| <= --tol-r, beam within --tol-a of it),
  overall and per range bin (--bin m), and the farthest bin with Pd >= 0.5;
- FA: detections that match no mover (ground, tree line, leakage, noise), per sweep;
- choix: with "fin_balayage", the chosen source of the "cibles" event: on the drone / on another mover /
  on nothing real / none.
"""

from __future__ import annotations

import argparse
import copy
import itertools
import json
import os
import queue
import sys
import time as _time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

HERE = Path(__file__).resolve().parent.parent  # radar/
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402


def _set_path(d: dict, dotted: str, value: Any) -> None:
    keys = dotted.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


def _num(v: str) -> Any:
    for f in (int, float):
        try:
            return f(v)
        except ValueError:
            pass
    return {"true": True, "false": False}.get(v.lower(), v)


def run_one(job: dict) -> dict:
    """One run: scenario + config + overrides -> scores. In its own process when run from a grid."""
    import server as S  # noqa: E402
    from sources.simu.radar import SimClock, make_radar
    from sources.simu.scene import Scene

    cfg_scene = copy.deepcopy(job["scene"])
    for k, v in job.get("scene_set", {}).items():
        _set_path(cfg_scene, k, v)
    scene = Scene(cfg_scene, job.get("seed"))
    clock = SimClock()
    S.time = SimpleNamespace(monotonic=clock.now, perf_counter=_time.perf_counter, sleep=_time.sleep, time=_time.time)
    S.diag.log = lambda *a, **k: None  # noqa: E731  (no log files from the bench)
    radar = make_radar(scene, clock, seed=job.get("seed") or 2)
    hub = S.Hub()
    steer = S.SpiSteer(radar.phaser)
    steer.name = "sim"
    sc = S.Scanner(radar, steer, hub, None)
    settings = dict(json.loads((HERE / "configs.example.json").read_text(encoding="utf-8"))["configs"][job["config"]])
    settings.update(job.get("set", {}))
    err = sc.update(settings)
    if err:
        return {"error": err, "job": job}
    q = hub.subscribe("banc")
    sc.start()
    duration = float(job.get("duration") or scene.duration)
    tol_r, tol_a, warm = float(job["tol_r"]), float(job["tol_a"]), int(job["warmup"])
    want_bw = float(settings.get("bw_mhz", sc.settings["bw_mhz"]))

    ready = False
    sweeps: list[dict] = []
    cur = {"drone_hit": False, "fa": 0, "other": 0, "truth_r": [], "hits": [], "t": [], "dets": []}
    dwells = radar.sdr.dwells
    t_wall = _time.perf_counter()
    while clock.t < duration:
        try:
            msg = q.get(timeout=2.0)
        except queue.Empty:
            if not sc.is_alive():
                break
            continue
        head, _, data = msg.partition("\ndata: ")
        ev = head.removeprefix("event: ")
        if ev == "config":
            d = json.loads(data)
            ready = abs(d["settings"]["bw_mhz"] - want_bw) < 1e-6
            cur = {"drone_hit": False, "fa": 0, "other": 0, "truth_r": [], "hits": [], "t": [], "dets": []}
            continue
        if not ready or ev not in ("step", "sweep", "cibles"):
            continue
        d = json.loads(data)
        if ev == "step":
            ang = d["angle"]
            t_obs = clock.t
            while dwells:  # the dwell of this step: the oldest one at this angle (older ones were dropped)
                ver, a, tm = dwells[0]
                if abs(a - ang) < 0.5:
                    t_obs = tm
                    dwells.popleft()
                    break
                dwells.popleft()
            movers = scene.movers_at(t_obs)
            cur["t"].append(t_obs)
            drone = [o for o in movers if o["kind"] == "drone"]
            if drone:
                cur["truth_r"].append(drone[0]["R"])
            for det in d["detections"]:
                match = None
                for o in movers:
                    if abs(o["az"] - ang) <= tol_a and abs(det["r"] - o["R"]) <= tol_r:
                        match = o
                        break
                cur["dets"].append((det["r"], ang, t_obs, "fa" if match is None else match["kind"]))
                if match is None:
                    cur["fa"] += 1
                elif match["kind"] == "drone":
                    cur["drone_hit"] = True
                    cur["hits"].append((det["r"] - match["R"], det["db"]))
                else:
                    cur["other"] += 1
        elif ev == "sweep":
            cur["mode"] = d.get("mode")
            sweeps.append(cur)
            cur = {"drone_hit": False, "fa": 0, "other": 0, "truth_r": [], "hits": [], "t": [], "dets": []}
        elif ev == "cibles" and sweeps:
            last = sweeps[-1]
            ch = d.get("choix")
            if ch is None:
                last["choix"] = "aucun"
            else:
                s = d["sources"][ch]
                t_obs = float(np.mean(last["t"])) if last["t"] else clock.t
                verdict = "faux"
                for o in scene.movers_at(t_obs):
                    if abs(o["az"] - s["a_fin"]) <= tol_a and abs(s["r"] - o["R"]) <= tol_r:
                        verdict = "drone" if o["kind"] == "drone" else "intrus"
                        if verdict == "drone":
                            last["choix_err"] = (s["r"] - o["R"], s["a_fin"] - o["az"])
                        break
                last["choix"] = verdict
    sc.stop_flag.set()
    sc.join(timeout=5)
    wall = _time.perf_counter() - t_wall
    return score(sweeps[warm:], job, float(job["bin"]), wall, clock.t, sc.settings)


def score(sw: list[dict], job: dict, bin_m: float, wall: float, sim_t: float, settings: dict) -> dict:
    out: dict[str, Any] = {"set": job.get("set", {}), "scene_set": job.get("scene_set", {}), "n_sweeps": len(sw),
                           "wall_s": round(wall, 1), "sim_s": round(sim_t, 1),
                           "rx_gain_fin": settings.get("rx_gain")}
    if not sw:
        return out
    with_drone = [s for s in sw if s["truth_r"]]
    out["pd"] = round(float(np.mean([s["drone_hit"] for s in with_drone])), 3) if with_drone else None
    out["fa_par_balayage"] = round(float(np.mean([s["fa"] for s in sw])), 2)
    out["intrus_par_balayage"] = round(float(np.mean([s["other"] for s in sw])), 2)
    bins: dict[int, list[bool]] = {}
    for s in with_drone:
        bins.setdefault(int(np.mean(s["truth_r"]) // bin_m), []).append(s["drone_hit"])
    out["pd_par_distance"] = {f"{k * bin_m:g}-{(k + 1) * bin_m:g}": [round(float(np.mean(v)), 2), len(v)]
                              for k, v in sorted(bins.items())}
    ok = [k for k, v in bins.items() if np.mean(v) >= 0.5]
    out["portee_pd50_m"] = (max(ok) + 1) * bin_m if ok else 0
    fa_pos: dict[tuple[int, int], int] = {}
    for s in sw:
        for r, a, _, kind in s["dets"]:
            if kind == "fa":
                key = (int(round(r / 2) * 2), int(round(a)))
                fa_pos[key] = fa_pos.get(key, 0) + 1
    out["fa_ou"] = [f"{r} m / {a:+d}° : {n}" for (r, a), n in sorted(fa_pos.items(), key=lambda kv: -kv[1])[:6]]
    hits = [h for s in sw for h in s["hits"]]
    if hits:
        out["err_r_med_m"] = round(float(np.median([h[0] for h in hits])), 2)
    mn = job.get("mn")
    if mn:  # confirmation: a detection counts only if m of the last n sweeps have one close to it
        m_, n_ = (int(v) for v in str(mn).split("/"))
        vmax = float(job.get("vmax", 20.0))
        conf_hit, conf_fa = [], []
        for k, s in enumerate(sw):
            hit, fa = False, 0
            for r, a, t, kind in s["dets"]:
                votes = 1
                for prev in sw[max(0, k - n_ + 1):k]:
                    if any(abs(a2 - a) <= 10 and abs(r2 - r) <= 2.5 + vmax * abs(t - t2) for r2, a2, t2, _ in prev["dets"]):
                        votes += 1
                if votes >= m_:
                    hit |= kind == "drone"
                    fa += kind == "fa"
            conf_hit.append(hit)
            conf_fa.append(fa)
        cb: dict[int, list[bool]] = {}
        for s, h in zip(sw, conf_hit):
            if s["truth_r"]:
                cb.setdefault(int(np.mean(s["truth_r"]) // bin_m), []).append(h)
        ok = [k for k, v in cb.items() if np.mean(v) >= 0.5]
        out["mn"] = {"regle": mn, "pd": round(float(np.mean([h for s, h in zip(sw, conf_hit) if s["truth_r"]] or [0])), 3),
                     "fa_par_balayage": round(float(np.mean(conf_fa)), 3),
                     "portee_pd50_m": (max(ok) + 1) * bin_m if ok else 0,
                     "pd_par_distance": {f"{k * bin_m:g}-{(k + 1) * bin_m:g}": round(float(np.mean(v)), 2) for k, v in sorted(cb.items())}}
    ch = [s.get("choix") for s in sw if "choix" in s]
    if ch:
        out["choix"] = {k: round(ch.count(k) / len(ch), 2) for k in ("drone", "intrus", "faux", "aucun")}
        errs = [s["choix_err"] for s in sw if "choix_err" in s]
        if errs:
            out["choix_err_a_med_deg"] = round(float(np.median(np.abs([e[1] for e in errs]))), 2)
    return out


def show(res: dict) -> None:
    if "error" in res:
        print("ERREUR :", res["error"])
        return
    tag = " ".join(f"{k}={v}" for k, v in {**res["scene_set"], **res["set"]}.items()) or "(config telle quelle)"
    print(f"\n== {tag}")
    print(f"   {res['n_sweeps']} balayages notés, {res['sim_s']} s simulées en {res['wall_s']} s, RX final {res.get('rx_gain_fin')} dB")
    if res["n_sweeps"] == 0:
        return
    print(f"   Pd {res.get('pd')}   portée Pd>=0.5 : {res.get('portee_pd50_m')} m   FA/balayage {res['fa_par_balayage']}"
          f"   intrus/balayage {res['intrus_par_balayage']}   erreur r médiane {res.get('err_r_med_m')} m")
    print("   Pd par distance : " + "  ".join(f"{k} m: {v[0]:.2f} ({v[1]})" for k, v in res["pd_par_distance"].items()))
    if res.get("fa_ou"):
        print("   fausses alarmes (distance / angle : nombre) : " + " | ".join(res["fa_ou"]))
    if "mn" in res:
        q = res["mn"]
        print(f"   confirmé {q['regle']} : Pd {q['pd']}  portée Pd>=0.5 {q['portee_pd50_m']} m  FA/balayage {q['fa_par_balayage']}")
        print("     " + "  ".join(f"{k} m: {v:.2f}" for k, v in q["pd_par_distance"].items()))
    if "choix" in res:
        print(f"   choix fin de balayage : {res['choix']}   erreur d'angle médiane {res.get('choix_err_a_med_deg')}°")


def main() -> None:
    ap = argparse.ArgumentParser(description="Banc de détection sur scène simulée")
    ap.add_argument("scenario")
    ap.add_argument("--config", default="cornet 90 m", help="configuration de configs.example.json")
    ap.add_argument("--set", action="append", default=[], help="réglage=valeur (serveur)")
    ap.add_argument("--set-scene", action="append", default=[], help="chemin.pointé=valeur (scénario)")
    ap.add_argument("--grid", action="append", default=[], help="réglage=v1,v2,... (produit cartésien ; préfixe scene: pour la scène)")
    ap.add_argument("--duration", type=float, default=None)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--warmup", type=int, default=3, help="balayages ignorés au début (gain auto)")
    ap.add_argument("--tol-r", type=float, default=2.5)
    ap.add_argument("--tol-a", type=float, default=10.0)
    ap.add_argument("--bin", type=float, default=10.0)
    ap.add_argument("--mn", default=None, help="confirmation M sur N balayages, ex. 2/3")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--json", default=None, help="écrit les résultats dans ce fichier")
    a = ap.parse_args()
    a.json = str(Path(a.json).resolve()) if a.json else None

    base = {"scene": json.loads(Path(a.scenario).read_text(encoding="utf-8")), "config": a.config,
            "set": dict((kv.split("=", 1)[0], _num(kv.split("=", 1)[1])) for kv in a.set),
            "scene_set": dict((kv.split("=", 1)[0], _num(kv.split("=", 1)[1])) for kv in a.set_scene),
            "duration": a.duration, "seed": a.seed, "warmup": a.warmup, "tol_r": a.tol_r, "tol_a": a.tol_a,
            "bin": a.bin, "mn": a.mn}
    axes = []
    for g in a.grid:
        k, vs = g.split("=", 1)
        axes.append([(k, _num(v)) for v in vs.split(",")])
    jobs = []
    for combo in itertools.product(*axes) if axes else [()]:
        j = copy.deepcopy(base)
        for k, v in combo:
            if k.startswith("scene:"):
                j["scene_set"][k[6:]] = v
            else:
                j["set"][k] = v
        jobs.append(j)
    print(f"scénario : {base['scene'].get('name')}  |  config « {a.config} »  |  {len(jobs)} essai(s)", flush=True)
    if len(jobs) == 1:
        results = [run_one(jobs[0])]
    else:
        with ProcessPoolExecutor(max_workers=min(a.jobs, len(jobs))) as ex:
            results = list(ex.map(run_one, jobs))
    for r in results:
        show(r)
    if len(results) > 1:
        print("\nclassement (portée Pd>=0.5, puis moins de FA) :")
        ok = [r for r in results if "pd" in r]
        for r in sorted(ok, key=lambda r: (-(r.get("portee_pd50_m") or 0), r["fa_par_balayage"])):
            tag = " ".join(f"{k}={v}" for k, v in {**r["scene_set"], **r["set"]}.items())
            c = r.get("mn")
            extra = f"   | confirmé {c['regle']} : {c['portee_pd50_m']:>5} m  FA {c['fa_par_balayage']}" if c else ""
            print(f"   {r.get('portee_pd50_m'):>5} m  Pd {r.get('pd')}  FA {r['fa_par_balayage']:>6}{extra}  {tag}")
    if a.json:
        Path(a.json).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
