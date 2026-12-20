"""Étape 3 : notre post-traitement sur les données de Kraft (partie 7), comparé au sien, trame par trame.

    python kraft/bis/comparaison_kraft.py [rapports/dev/img/kraft-comparaison.png]
    KRAFT_NPY=chemin/NOM_..._256.npy python kraft/bis/comparaison_kraft.py   (autre enregistrement à son format)

Trois traitements d'une trame (256 chirps x 1079 points, faisceau fixe) :
  K   : le sien (kraft_coeur : pulse_canceller 2 impulsions + freq_process, sans écrêtage) ; le pic hors de la
        vitesse nulle (|v| > 0,5 m/s), entre 5 et 120 m, donne la position du drone (« vérité ») ;
  S   : notre « spectre » (serveur, mode habituel) : puissance moyenne des chirps, fond en puissance soustrait
        (moyenne des 77 trames, comme un fond enregistré) + plancher médian (apply_bg) ;
  M   : notre MTI (radar/traitements/rd.py, mti_rampes, le code du serveur) sur ses chirps passés en distance :
        moyenne des chirps retirée, FFT en vitesse, |v| < 0,5 m/s coupé, max sur les vitesses ;
  C   : notre « cohérent » (radar/traitements/coherent.py) : moyenne complexe des chirps (vitesse nulle), fond
        complexe aligné en phase (77 trames), changement normalisé par la fluctuation du fond.
Pour chacun : niveau au-dessus du bruit CFAR (CA, garde +-2 m, référence 6 m de chaque côté) à la distance vraie
(+-1 m), et détection = la plus forte case au-dessus du seuil (biais 10 dB) au-delà de 5 m tombe à +-1,5 m du drone.
Pas de champ vide dans ses données : le fond est la moyenne des trames (le drone bouge, il s'y dilue).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
sys.path.insert(0, str(ICI.parents[1] / "radar"))
from kraft_coeur import Kraft  # noqa: E402
from traitements import coherent as co  # noqa: E402
from traitements import rd  # noqa: E402

# KRAFT_NPY : autre fichier au même format (ex. un enregistrement de kraft/bis/acquisition_kraft.py, phases B et C)
DONNEES = Path(os.environ.get("KRAFT_NPY") or ICI.parents[1] / "donnees" / "kraft-partie7" / "phaser_amp_4MSPS_500M_300u_256_m3dB.npy")
R_MIN, R_MAX = 5.0, 120.0
BIAIS_DB = 10.0
TOL_NIVEAU, TOL_DET = 1.0, 1.5


def ca_cfar(p: np.ndarray, garde: int, ref: int) -> np.ndarray:
    """Bruit CA (moyenne des 2 côtés, puissance linéaire), comme sources.phaser.ca_cfar sans le biais."""
    c = np.concatenate(([0.0], np.cumsum(p)))
    n = len(p)
    i = np.arange(n)
    lo1, lo0 = np.clip(i - garde - ref, 0, n), np.clip(i - garde, 0, n)
    hi0, hi1 = np.clip(i + garde + 1, 0, n), np.clip(i + garde + 1 + ref, 0, n)
    s = (c[lo0] - c[lo1]) + (c[hi1] - c[hi0])
    m = (lo0 - lo1) + (hi1 - hi0)
    return s / np.maximum(m, 1)


def mesure(p: np.ndarray, R: np.ndarray, r_vrai: float, garde: int, ref: int):
    """(niveau dB au-dessus du bruit CFAR à r_vrai, détecté ?, distance de la plus forte détection)."""
    bruit = ca_cfar(p, garde, ref)
    snr = 10 * np.log10(np.maximum(p, 1e-30) / np.maximum(bruit, 1e-30))
    band = (R > R_MIN) & (R < R_MAX)
    près = band & (np.abs(R - r_vrai) <= TOL_NIVEAU)
    niveau = float(snr[près].max())
    det = band & (snr > BIAIS_DB)
    if not det.any():
        return niveau, False, None
    k = np.flatnonzero(det)[np.argmax(p[det])]
    return niveau, abs(R[k] - r_vrai) <= TOL_DET, float(R[k])


def main() -> None:
    k = Kraft.depuis_fichier(DONNEES)
    ax = k.ax
    nt, nc, ns = k.all_data.shape
    fs, tone = ax.sample_rate, ax.signal_freq
    # --- K : son image distance-Doppler (log10 de |FFT2|, lignes = fftshift des fréquences, colonnes = vitesse)
    fK = np.fft.fftshift(np.fft.fftfreq(ns, 1 / fs))
    RK = (fK - tone) * 3e8 / (2 * ax.slope)
    vK = np.linspace(-ax.max_doppler_vel, ax.max_doppler_vel, nc)
    # --- nos profils : chaque chirp ramené à 0 Hz (ton à 100 kHz), fenêtre de Hann, FFT
    p = co.Params(fs=fs, tone=tone, ramp_s=ax.ramp_time_s, slope=ax.slope, range_offset=0.0, nfft=2048)
    RC = p.ranges()
    n = np.arange(ns)
    w = np.hanning(ns)
    mix = np.exp(-2j * np.pi * tone * n / fs) * w
    prof_c, prof_s, prof_m = [], [], []
    pm = rd.RDParams(fs=fs, tone=tone, ramp_s=ax.ramp_time_s, slope=ax.slope, range_offset=0.0, nfft_d=nc,
                     notch_mps=0.5, lam=ax.wavelength)
    for i in range(nt):
        sp = np.fft.fft(np.asarray(k.all_data[i]) * mix, p.nfft, axis=1)
        prof_c.append(sp.mean(0))                 # cohérent : moyenne complexe des chirps
        prof_s.append(np.mean(np.abs(sp) ** 2, 0))  # spectre : puissance moyenne des chirps
        P, _ = rd.mti_rampes(sp, ax.PRI, pm)
        prof_m.append(P.max(0))                   # MTI : max sur les vitesses
    prof_s = np.array(prof_s)
    bg_s = prof_s.mean(0)
    fond = co.Fond([prof_c], p, R_MAX)
    pos = np.fft.fftfreq(p.nfft) >= 0
    dr_c = abs(RC[1] - RC[0])
    dr_k = abs(RK[1] - RK[0])
    gk, rk = int(round(2.0 / dr_k)), int(round(6.0 / dr_k))
    gc, rc = int(round(2.0 / dr_c)), int(round(6.0 / dr_c))
    lignes = []
    for i in range(nt):
        rdk = 10 ** (2 * k.brut(i))               # puissance
        band = (RK > R_MIN) & (RK < R_MAX)
        mob = (np.abs(vK) > 0.5) & (np.abs(vK) < 0.9 * ax.max_doppler_vel)  # bord de l'axe : artefact
        sub = rdk[np.ix_(band, mob)]
        a, b = np.unravel_index(np.argmax(sub), sub.shape)
        r_vrai, v_vrai = float(RK[band][a]), float(vK[mob][b])
        col = rdk[:, np.flatnonzero(mob)[b]]      # sa colonne de vitesse : CFAR le long de la distance
        nK = mesure(col, RK, r_vrai, gk, rk)
        ps = np.maximum(prof_s[i] - bg_s, 0) + np.median(bg_s)
        nS = mesure(ps[pos], RC[pos], r_vrai, gc, rc)
        tc = fond.changement(prof_c[i], 0)
        nC = mesure(tc[pos], RC[pos], r_vrai, gc, rc)
        nM = mesure(prof_m[i][pos], RC[pos], r_vrai, gc, rc)
        lignes.append((i, r_vrai, v_vrai, nK, nS, nC, nM))
    print("trame  R vrai  v vrai |  Kraft (dB, det) | spectre (dB, det) | cohérent (dB, det) | notre MTI (dB, det)")
    for i, r, v, nK, nS, nC, nM in lignes:
        f = lambda m: f"{m[0]:5.1f} {'oui' if m[1] else ' - '}"  # noqa: E731
        print(f"{i:4d}  {r:6.1f}  {v:+5.1f}  |  {f(nK)}       |  {f(nS)}        |  {f(nC)}         |  {f(nM)}")
    # trames où le drone ressort chez Kraft (> 10 dB dans sa colonne) : ailleurs, sa position est inconnue
    ok = np.array([l[3][0] > BIAIS_DB for l in lignes])
    r = np.array([l[1] for l in lignes])
    far = ok & (r > 50)
    print(f"{ok.sum()} trames où le drone ressort chez Kraft (dont {far.sum()} au-delà de 50 m) :")
    for nom, j in (("Kraft", 3), ("spectre", 4), ("cohérent", 5), ("notre MTI", 6)):
        d = np.array([l[j][1] for l in lignes])
        lv = np.array([l[j][0] for l in lignes])
        print(f"  {nom:9s}: détecté {100 * d[ok].mean():3.0f} % ; au-delà de 50 m {100 * d[far].mean():3.0f} % ; "
              f"niveau médian {np.median(lv[ok]):5.1f} dB (au-delà de 50 m {np.median(lv[far]):5.1f} dB)")
    if len(sys.argv) > 1:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax2 = plt.subplots(1, 2, figsize=(14, 5))
        fr = [l[0] for l in lignes]
        ax2[0].plot(fr, [l[1] for l in lignes], "k.-")
        ax2[0].set(xlabel="trame", ylabel="distance du drone (m)", title="Drone (pic de son image distance-vitesse)")
        for nom, j, c in (("Kraft (MTI + distance-vitesse)", 3, "tab:red"), ("notre spectre (fond en puissance)", 4, "tab:blue"),
                          ("notre cohérent (vitesse nulle, fond complexe)", 5, "tab:green"),
                          ("notre MTI (rd.py, serveur)", 6, "tab:purple")):
            lv = [l[j][0] for l in lignes]
            ax2[1].plot(fr, lv, ".-", color=c, label=nom)
            ax2[1].plot([l[0] for l in lignes if l[j][1]], [l[j][0] for l in lignes if l[j][1]], "o", color=c, mfc="none")
        ax2[1].axhline(BIAIS_DB, color="k", lw=0.6)
        ax2[1].set(xlabel="trame", ylabel="niveau au-dessus du bruit CFAR (dB)",
                   title="Niveau du drone (cercles : détecté, seuil 10 dB)")
        ax2[1].legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(sys.argv[1], dpi=90)
        print("figure :", sys.argv[1])


if __name__ == "__main__":
    main()
