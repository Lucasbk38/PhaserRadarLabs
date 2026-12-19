"""Traitement COHÉRENT : chirps découpés, profil complexe, phase alignée, fond complexe (rapports/dev/humain-coherent.md).

Pourquoi : la FFT longue du serveur porte sur des rampes non synchronisées et le fond y est soustrait en puissance :
le fouillis fixe (sol, arbres, montage) reste, et un humain à 20-40 m s'y noie. Ici :
1. la capture continue (rampe triangulaire non déclenchée) est découpée en montées, repérées sur la fuite
   émission -> réception (créneau de fréquence instantanée qui bascule à chaque demi-rampe) ;
2. chaque montée est ramenée à 0 Hz avec l'indice ABSOLU d'échantillon, FFT (Hann), puis moyenne cohérente
   des montées : un profil complexe (Doppler nul) par capture ;
3. fond complexe = moyenne de plusieurs balayages du champ vide, avec sa fluctuation à chaque distance ;
4. chaque profil est aligné en phase sur le fond (phase a + b * case ajustée sur le fouillis fort : la phase
   du ton au début de la capture est quelconque, le début de la rampe tombe entre deux échantillons) ;
5. changement = |profil - fond|^2 / fluctuation du fond : 0 dB = champ vide normal. Un écho fixe s'annule ;
   un humain (présent, qui respire : lambda = 2,5 cm) ressort.

Mêmes fonctions en rejeu et sur le terrain (le serveur les appelle sur les tampons bruts de la Pluto).
Python 3.9 (Pi) : pas de syntaxe 3.10+.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

C = 3e8
NFFT = 1024          # FFT d'une montée (264 points à 0,6 MS/s et 500 µs) : cases de ~0,44 m à 100 MHz
SKIP_FRAC = 0.1      # début de chaque montée sauté (comme Kraft)
MARGE = 6            # points gardés loin de la bascule suivante
MAX_CHIRPS = None    # toutes les montées de la capture (65536 points : ~109) ; un nombre pour limiter
VAR_SMOOTH = 9       # cases : lissage de la fluctuation du fond (estimation plus stable)
REF_PERCENTILE = 80  # cases fortes du fond qui servent de repère de phase


@dataclass
class Params:
    fs: float
    tone: float
    ramp_s: float
    slope: float
    range_offset: float
    nfft: int = NFFT

    @property
    def demi(self) -> float:
        return self.ramp_s * self.fs

    def ranges(self) -> np.ndarray:
        """Distance (m) de chaque case du profil (FFT non décalée ; les cases négatives sont l'image)."""
        f = np.fft.fftfreq(self.nfft, 1 / self.fs)
        return f * C / (2 * self.slope) - self.range_offset


def _box(x: np.ndarray, n: int) -> np.ndarray:
    if n <= 1:
        return x
    k = np.ones(n) / n
    return np.convolve(np.pad(x, n // 2, mode="edge"), k, mode="valid")[: len(x)]


def debuts_montees(x: np.ndarray, p: Params) -> Tuple[np.ndarray, int, float]:
    """Indices de début des montées (après SKIP_FRAC), longueur gardée, écart RMS des bascules à la grille
    (échantillons : qualité). Même méthode que kraft/bis/decoupeur.py (validée sur le terrain du 2026-12-18)."""
    demi = float(p.demi)
    n = np.arange(len(x))
    y = x * np.exp(-2j * np.pi * p.tone * n / p.fs)
    lis = max(5, int(demi / 12))
    # fréquence instantanée lissée = angle de la somme glissante de y[k+1] conj(y[k]) sur W points (pondérée par
    # l'amplitude, sans dépliage de phase) : même bascules que l'ancien filtre médian (écart <= 1 échantillon sur
    # 1050 captures du 2026-12-18), 9 fois plus rapide (le Pi doit suivre le rythme des lectures)
    W = int(demi / 6)
    cs = np.concatenate(([0], np.cumsum(y[1:] * np.conj(y[:-1]))))
    fm = np.angle(cs[W:] - cs[:-W])
    s = np.sign(fm - np.median(fm))
    e = np.flatnonzero(np.diff(s) != 0) + 1 + (W - 1) // 2
    e = e[(e > lis) & (e < len(x) - lis)]
    if len(e) < 4:
        raise ValueError("découpage impossible : moins de 4 bascules de la rampe dans la capture")
    t0 = (np.angle(np.mean(np.exp(2j * np.pi * e / demi))) % (2 * np.pi)) * demi / (2 * np.pi)
    r = (e - t0 + demi / 2) % demi - demi / 2
    ok = np.abs(r) < demi / 10
    if ok.sum() >= 4:
        t0 = t0 + float(np.median(r[ok]))
        r = (e - t0 + demi / 2) % demi - demi / 2
        ok = np.abs(r) < demi / 10
    ecart = float(np.sqrt(np.mean(r[ok] ** 2))) if ok.any() else float("inf")
    h = (W - 1) // 2   # fm[k] est centré sur l'échantillon k + h
    a0 = max(0, int(t0) + 5 - h)
    signe0 = int(np.sign(np.median(fm[a0:max(a0 + 1, int(t0 + demi) - 5 - h)]) - np.median(fm))) or 1
    skip = int(round(SKIP_FRAC * demi))
    long = int(np.floor(demi)) - skip - MARGE
    t = t0 if signe0 == 1 else t0 + demi   # montées : créneau de fuite positif
    while t - 2 * demi > 0:
        t -= 2 * demi
    deb: List[int] = []
    while True:
        d = int(np.ceil(t)) + skip
        if d + long > len(x):
            break
        if d >= 0:
            deb.append(d)
        t += 2 * demi
    return np.asarray(deb[:MAX_CHIRPS] if MAX_CHIRPS else deb, dtype=int), long, ecart


def profil(x: np.ndarray, p: Params) -> Tuple[np.ndarray, float]:
    """Voie somme complexe d'une capture -> profil complexe (moyenne cohérente des montées), écart RMS."""
    deb, long, ecart = debuts_montees(x, p)
    if len(deb) == 0:
        raise ValueError("découpage impossible : aucune montée complète")
    n = deb[:, None] + np.arange(long)[None, :]
    y = x[n] * np.exp(-2j * np.pi * p.tone * n / p.fs)
    sp = np.fft.fft(y * np.hanning(long), p.nfft, axis=1)
    return sp.mean(axis=0), ecart


def aligner(prof: np.ndarray, ref: np.ndarray, cases: np.ndarray) -> np.ndarray:
    """Retire de prof la phase a + b*case qui l'écarte de ref (ajustée sur les cases fortes de ref)."""
    k = np.arange(len(prof))
    z = prof[cases] * np.conj(ref[cases])
    wt = np.abs(z)
    b = 0.0
    for _ in range(2):
        zz = z * np.exp(-1j * b * cases)
        dk = np.diff(cases)
        pr = (zz[1:] * np.conj(zz[:-1]))[dk == 1]
        if len(pr):
            b += float(np.angle(np.sum(pr)))
        zz = z * np.exp(-1j * b * cases)
        a = float(np.angle(np.sum(zz)))
        res = np.angle(zz * np.exp(-1j * a))
        A = np.stack([np.ones(len(cases)), cases.astype(float)], 1) * wt[:, None]
        sol = np.linalg.lstsq(A, res * wt, rcond=None)[0]
        b += float(sol[1])
    a = float(np.angle(np.sum(z * np.exp(-1j * b * cases))))
    return prof * np.exp(-1j * (a + b * k))


class Fond:
    """Fond complexe par angle : moyenne alignée + fluctuation (variance lissée) de plusieurs captures."""

    def __init__(self, profils_par_angle: List[List[np.ndarray]], p: Params, r_max: float):
        R = p.ranges()
        band = (R > 2.0) & (R < r_max)
        self.mean: List[np.ndarray] = []
        self.var: List[np.ndarray] = []
        self.cases: List[np.ndarray] = []
        for lst in profils_par_angle:
            x = np.asarray(lst)
            ref = x[0]
            for _ in range(3):
                pw = np.abs(ref) ** 2
                cases = np.flatnonzero(band & (pw > np.percentile(pw[band], REF_PERCENTILE)))
                xa = np.array([aligner(v, ref, cases) for v in x])
                ref = xa.mean(0)
            v = np.mean(np.abs(xa - ref) ** 2, 0) if len(x) > 1 else np.abs(ref) ** 2 * 1e-2
            v = _box(v, VAR_SMOOTH)
            self.mean.append(ref)
            self.var.append(np.maximum(v, 1e-12 * float(np.max(v)) + 1e-30))
            self.cases.append(cases)
        self.n = [len(v) for v in profils_par_angle]

    def changement(self, prof: np.ndarray, i: int) -> np.ndarray:
        """|profil aligné - fond|^2 / fluctuation du fond, angle i (1 = champ vide normal)."""
        pa = aligner(prof, self.mean[i], self.cases[i])
        return np.abs(pa - self.mean[i]) ** 2 / self.var[i]


def sur_grille(val: np.ndarray, p: Params, bin_range: np.ndarray, floor: Optional[float] = None) -> np.ndarray:
    """Valeurs par case du profil (côté distances positives de la FFT) -> cases de la FFT longue du serveur
    (grid.bin_range), par interpolation : le CFAR, l'affichage et la fin de balayage restent les mêmes."""
    R = p.ranges()
    pos = np.flatnonzero(np.fft.fftfreq(p.nfft) >= 0)
    fl = float(np.median(val[pos])) if floor is None else floor
    return np.interp(bin_range, R[pos], val[pos], left=fl, right=fl)
