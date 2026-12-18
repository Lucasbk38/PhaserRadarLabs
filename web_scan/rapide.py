#!/usr/bin/env python3
"""Test rapide (quelques secondes) du MTI sur un faisceau fixe, sans le Scanner : drone à plusieurs distances,
en stationnaire (dérive) ou en approche, devant la lisière du scénario.
Pour chaque distance : marge du drone (dB au-dessus du seuil local) et pire fouillis hors drone (dB au-dessus
du seuil local), avec seuil = médiane du profil (« plancher ») ou = carte de fond (moyenne de la scène vide,
même faisceau) x facteur. Marge drone > 0 et fouillis < 0 : détecté sans fausse alarme.
  python web_scan/rapide.py web_scan/scenarios/clairiere_stationnaire.json --notch 0.1 --n 65536
"""
from __future__ import annotations
import argparse, copy, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fmcw_core as core  # noqa: E402
from simu.scene import Scene  # noqa: E402
from simu.radar import SimClock, make_radar  # noqa: E402
from detect import rd  # noqa: E402


def profiles(cfg: dict, angle: float, n: int, k: int, bw: float, rx: float, notch: float, seed: int, avg: int = 1):
    sc = Scene(cfg, seed=seed); clk = SimClock()
    r = make_radar(sc, clk, seed=seed); r.set_bw(bw); r.set_n_samples(n)
    r.sdr.rx_hardwaregain_chan0 = r.sdr.rx_hardwaregain_chan1 = rx
    r.steer(angle)
    n_ramps = max(2, int(n / (r.ramp_time_s * core.sample_rate)))
    p = rd.RDParams(fs=core.sample_rate, tone=r.tone_freq, ramp_s=r.ramp_time_s, slope=r.slope,
                    range_offset=r.range_offset, nfft_d=max(32, 1 << int(np.ceil(np.log2(n_ramps)))),
                    notch_mps=notch, lam=core.C / (core.output_freq + r.bw / 2 - core.center_freq))
    out = []
    for _ in range(k):
        acc = 0
        for _ in range(avg):  # captures successives du même faisceau, profils additionnés (non cohérent)
            d = r.sdr.rx()
            prof, rr, _ = rd.mti_profile(np.asarray(d[0]) + np.asarray(d[1]), p)
            acc = acc + prof
        out.append(acc / avg)
        clk.t += 0.5  # le faisceau revient ~2 fois par seconde
    return np.array(out), rr


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("--ranges", default="30,45,60,75,90")
    ap.add_argument("--mode", choices=["stationnaire", "approche"], default="stationnaire")
    ap.add_argument("--speed", type=float, default=5.0, help="approche : vitesse radiale (m/s)")
    ap.add_argument("--jitter", type=float, default=0.2, help="stationnaire : amplitude de dérive (m)")
    ap.add_argument("--rcs", type=float, default=0.02)
    ap.add_argument("--alt", type=float, default=10.0)
    ap.add_argument("--notch", type=float, default=0.5)
    ap.add_argument("--n", type=int, default=65536)
    ap.add_argument("--k", type=int, default=20, help="captures par distance")
    ap.add_argument("--bw", type=float, default=100e6)
    ap.add_argument("--rx", type=float, default=36)
    ap.add_argument("--snr", type=float, default=45, help="radar.snr_ref_db")
    ap.add_argument("--avg", type=int, default=1, help="captures additionnées par passage")
    ap.add_argument("--fond", type=float, default=3.0, help="facteur (puissance) de la carte de fond, en dB")
    a = ap.parse_args()
    base = json.load(open(a.scenario, encoding="utf-8"))
    base.setdefault("radar", {})["snr_ref_db"] = a.snr
    empty = copy.deepcopy(base); empty["movers"] = []
    fond, rr = profiles(empty, 0.0, a.n, a.k, a.bw, a.rx, a.notch, seed=7, avg=a.avg)
    fmap = fond.mean(0)
    print(f"notch {a.notch} m/s  n {a.n} x{a.avg}  snr_ref {a.snr} dB  mode {a.mode}  fond x{a.fond} dB")
    print("   R    | plancher : drone  fouillis | carte de fond : drone  fouillis | Pd/FA (fond, seuil 7 dB)")
    for R in [float(x) for x in a.ranges.split(",")]:
        cfg = copy.deepcopy(base)
        if a.mode == "stationnaire":
            m = {"name": "drone", "kind": "drone", "rcs": a.rcs, "rcs_tau_s": 0.2, "jitter_m": a.jitter,
                 "path": [[0, R, 0, a.alt], [1e4, R, 0, a.alt]]}
        else:
            T = 20.0
            m = {"name": "drone", "kind": "drone", "rcs": a.rcs, "rcs_tau_s": 0.2,
                 "path": [[0, R + a.speed * T / 2, 0, a.alt], [T, R - a.speed * T / 2, 0, a.alt]]}
        cfg["movers"] = [m]
        P, _ = profiles(cfg, 0.0, a.n, a.k, a.bw, a.rx, a.notch, seed=11, avg=a.avg)
        sc = Scene(cfg, seed=11)
        dm1, cm1, dm2, cm2, hits, fas = [], [], [], [], 0, 0
        for i, prof in enumerate(P):
            t = i * (a.avg * (a.n / core.sample_rate + 0.008) + 0.5)
            mv = sc.movers_at(t)
            Rd = mv[0]["R"] if mv else R
            near = np.abs(rr - Rd) < 2.0
            floor = np.median(prof)
            thr = np.maximum(floor * 10 ** 0.7, fmap * 10 ** (a.fond / 10))
            dm1.append(10 * np.log10(prof[near].max() / floor)); cm1.append(10 * np.log10(prof[~near].max() / floor))
            dm2.append(10 * np.log10(prof[near].max() / thr[near][prof[near].argmax()]))
            cm2.append(10 * np.log10((prof[~near] / thr[~near]).max()))
            hits += dm2[-1] > 0; fas += cm2[-1] > 0
        md = lambda x: float(np.median(x))
        print(f"  {R:5.0f}  |      {md(dm1):5.1f}  {md(cm1):6.1f}     |          {md(dm2):6.1f}  {md(cm2):6.1f}    |"
              f"  Pd {hits / len(P):.2f}  FA {fas / len(P):.2f}")


if __name__ == "__main__":
    main()
