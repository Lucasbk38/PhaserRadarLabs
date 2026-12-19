"""Profils de distance COHÉRENTS (complexes) de nos captures, alignés en phase d'une capture à l'autre.

Pourquoi : en puissance, un humain immobile se confond avec le fouillis fixe (sol, arbres, setup). En complexe,
un écho fixe garde la même phase d'un balayage à l'autre, alors qu'un humain debout bouge de quelques mm
(respiration, balancement) : à 12 GHz (lambda = 2,5 cm) sa phase change. Et la soustraction du champ vide en
complexe enlève bien plus de fouillis que la soustraction en puissance.

Chaque capture (un angle d'un sweep_*.npz) :
1. voie somme, découpée en montées (decoupeur), ramenée autour de 0 Hz avec l'indice ABSOLU d'échantillon ;
2. FFT de chaque montée (Hann), moyenne cohérente des montées -> profil complexe (Doppler nul) ;
3. alignement sur une référence : la phase du ton émis est quelconque au début de la capture (constante sur
   toutes les distances) et le début de la rampe tombe entre deux échantillons (phase linéaire en fréquence) :
   on ajuste phase = a + b * case sur les cases fortes de la référence (le fouillis fixe sert de repère), puis on
   retire cette phase.
"""

from __future__ import annotations

import numpy as np

from decoupeur import decouper, fronts, voie_somme

C = 3e8


class Profileur:
    def __init__(self, meta: dict, nfft: int = 1024, sens: int = +1):
        self.fs = meta["sample_rate"]
        self.tone = meta["tone_freq"]
        self.slope = meta["bw"] / meta["ramp_time_s"]
        self.off = meta["range_offset"] + meta["settings"].get("range_corr", 0.0)
        self.demi = meta["ramp_time_s"] * self.fs
        self.nfft = nfft
        self.sens = sens
        f = np.fft.fftfreq(nfft, 1 / self.fs)
        self.dist = f * C / (2 * self.slope)   # distance brute (sans décalage), signée

    def profil(self, iq_angle: np.ndarray) -> np.ndarray:
        x = voie_somme(iq_angle)
        g = fronts(x, self.fs, self.tone, self.demi)
        skip = int(round(0.1 * g.demi))
        long = int(np.floor(g.demi)) - skip - 6
        ch = decouper(x, g, self.sens)[:54]
        # indices absolus des débuts (même calcul que decouper) pour la descente en fréquence cohérente
        t = g.t0 if g.signe0 == self.sens else g.t0 + g.demi
        while t - g.demi * 2 > 0:
            t -= 2 * g.demi
        debuts = []
        while len(debuts) < len(ch):
            d = int(np.ceil(t)) + skip
            if d >= 0 and d + long <= len(x):
                debuts.append(d)
            t += 2 * g.demi
        n = np.asarray(debuts)[:, None] + np.arange(long)[None, :]
        y = ch * np.exp(-2j * np.pi * self.tone * n / self.fs)
        w = np.hanning(long)
        sp = np.fft.fft(y * w, self.nfft, axis=1)
        return sp.mean(axis=0)


def aligner(p: np.ndarray, ref: np.ndarray, cases: np.ndarray) -> np.ndarray:
    """Retire de p la phase a + b*k qui l'écarte de ref (ajustée sur les cases fortes 'cases')."""
    k = np.arange(len(p))
    z = p[cases] * np.conj(ref[cases])
    wt = np.abs(z)
    # pente : déphasage moyen entre cases voisines (robuste aux sauts de 2 pi), puis constante
    b = 0.0
    for _ in range(2):
        zz = z * np.exp(-1j * b * cases)
        dk = np.diff(cases)
        pr = (zz[1:] * np.conj(zz[:-1]))[dk == 1]
        if len(pr):
            b += np.angle(np.sum(pr))
        zz = z * np.exp(-1j * b * cases)
        a = np.angle(np.sum(zz))
        # affinage moindres carrés sur la phase résiduelle
        r = np.angle(zz * np.exp(-1j * a))
        A = np.stack([np.ones_like(cases, dtype=float), cases.astype(float)], 1) * wt[:, None]
        sol, *_ = np.linalg.lstsq(A, r * wt, rcond=None)
        b += sol[1]
    zz = z * np.exp(-1j * b * cases)
    a = np.angle(np.sum(zz))
    return p * np.exp(-1j * (a + b * k))
