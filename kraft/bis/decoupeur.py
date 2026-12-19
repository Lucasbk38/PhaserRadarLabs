"""Découpeur : nos captures continues (rampe triangulaire non déclenchée) -> matrice de chirps au format de Kraft.

Notre Phaser émet en continu une rampe triangulaire : montée de ramp_time_s puis descente de ramp_time_s, sans
déclenchement. Une capture de n échantillons (sweep_*.npz de server.py --record) contient donc ~n / (2 x
ramp_time_s x fs) périodes, qui commencent n'importe où dans la capture. Kraft, lui, déclenche chaque chirp
(TDD) et reçoit directement une matrice chirps x points.

Méthode (mesurée sur le terrain du 2026-12-18, voir kraft/CLAUDE.md) :
1. Voie somme (voie 0 + voie 1, comme Kraft), ramenée autour de 0 Hz (fréquence du ton, tone_freq).
2. La fuite émission -> réception domine : sa fréquence instantanée, lissée, est un créneau d'environ
   +-600 Hz qui bascule à chaque changement de sens de la rampe (toutes les ramp_time_s).
3. On repère les bascules, puis on ajuste une grille strictement périodique (début t0, demi-période P) par
   moindres carrés : la rampe vient d'un PLL, sa période ne varie pas dans une capture ; l'écart des bascules à la
   grille donne la qualité du découpage.
4. Chaque montée (ou descente) devient un chirp : on saute skip (10 % de la rampe, comme Kraft saute le début de
   sa dent de scie) et on garde les points suivants, en restant loin de la bascule suivante.

Le sens (montée ou descente) se choisit avec `sens` : la montée met les cibles du côté des distances positives
de la formule de Kraft (vérifié sur la scène : voir rapports/dev/kraft-decoupage.md).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d


@dataclass
class Grille:
    t0: float          # premier front (échantillons, fractionnaire)
    demi: float        # demi-période = durée d'une montée (échantillons)
    signe0: int        # signe du créneau juste après t0 (+1 / -1)
    ecart_rms: float   # écart RMS des fronts mesurés à la grille (échantillons) : qualité
    n_fronts: int      # fronts retrouvés sur la grille (à moins de demi/10)
    n_attendus: int = 0  # fronts attendus dans la capture


def voie_somme(iq_angle: np.ndarray, lecture: int = 0) -> np.ndarray:
    """iq d'un angle d'un sweep_*.npz (lectures, voies, n, I/Q) -> voie somme complexe (comptes ADC)."""
    x = iq_angle[lecture].astype(np.float64)
    return (x[0, :, 0] + 1j * x[0, :, 1]) + (x[1, :, 0] + 1j * x[1, :, 1])


def fronts(x: np.ndarray, fs: float, tone: float, demi_nominal: float) -> Grille:
    """Bascules de la rampe, lues sur la fuite, puis grille périodique ajustée."""
    n = np.arange(len(x))
    y = x * np.exp(-2j * np.pi * tone * n / fs)
    lis = max(5, int(demi_nominal / 12))
    yl = uniform_filter1d(y.real, lis) + 1j * uniform_filter1d(y.imag, lis)
    fi = np.diff(np.unwrap(np.angle(yl))) * fs / (2 * np.pi)
    fm = median_filter(fi, int(demi_nominal / 6) | 1)
    s = np.sign(fm - np.median(fm))
    e = np.flatnonzero(np.diff(s) != 0) + 1
    e = e[(e > lis) & (e < len(x) - lis)]
    if len(e) < 4:
        raise ValueError("découpage impossible : moins de 4 bascules de la rampe dans la capture")
    # La demi-période est celle du PLL (ramp_time_s x fs, 300,000 échantillons mesurés sur le terrain) : on ne cherche
    # que le décalage t0, par moyenne circulaire des fronts modulo la demi-période (robuste aux faux fronts du
    # créneau bruité), puis on l'affine par moindres carrés sur les fronts proches de la grille.
    demi = float(demi_nominal)
    ph = np.exp(2j * np.pi * e / demi)
    t0 = (np.angle(np.mean(ph)) % (2 * np.pi)) * demi / (2 * np.pi)
    r = (e - t0 + demi / 2) % demi - demi / 2
    ok = np.abs(r) < demi / 10
    if ok.sum() >= 4:
        t0 = t0 + float(np.median(r[ok]))
        r = (e - t0 + demi / 2) % demi - demi / 2
        ok = np.abs(r) < demi / 10
    attendus = int(len(x) / demi)
    signe0 = int(np.sign(np.median(fm[int(t0) + 5:int(t0 + demi) - 5]) - np.median(fm))) or 1
    return Grille(t0=float(t0), demi=demi, signe0=signe0,
                  ecart_rms=float(np.sqrt(np.mean(r[ok] ** 2))) if ok.any() else float("inf"),
                  n_fronts=int(ok.sum()), n_attendus=attendus)


def decouper(x: np.ndarray, g: Grille, sens: int, skip_frac: float = 0.1, marge: int = 6,
             garder: int | None = None) -> np.ndarray:
    """Chirps (montées si sens = +1, descentes si sens = -1) -> matrice chirps x points, même longueur pour tous.
    sens est le signe du créneau de fuite pendant la demi-rampe voulue."""
    skip = int(round(skip_frac * g.demi))
    long = garder or int(np.floor(g.demi)) - skip - marge
    debuts = []
    t = g.t0 if g.signe0 == sens else g.t0 + g.demi   # première demi-rampe du bon sens
    while t - g.demi * 2 > 0:   # demi-rampes du bon sens avant le premier front repéré
        t -= 2 * g.demi
    while True:
        d = int(np.ceil(t)) + skip
        if d >= 0 and d + long <= len(x):
            debuts.append(d)
        elif d + long > len(x):
            break
        t += 2 * g.demi
    return np.stack([x[d:d + long] for d in debuts])


def config_kraft(meta: dict, g: Grille, n_chirps: int) -> np.ndarray:
    """Config au format de Kraft : [sample_rate, signal_freq, output_freq, num_chirps, chirp_BW, ramp_time_s,
    frame_length_ms]. frame_length_ms = intervalle entre deux chirps (une période complète du triangle)."""
    fs = meta["sample_rate"]
    pri_ms = 2 * g.demi / fs * 1e3
    rf = meta["output_freq"] - meta["center_freq"] + meta["bw"] / 2   # fréquence émise (comme radar/traitements/rd.py)
    return np.array([fs, meta["tone_freq"], rf, n_chirps, meta["bw"], meta["ramp_time_s"], pri_ms])
