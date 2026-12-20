"""A3 : bilan de mesure, Kraft (partie 7) contre nous (terrain du 2026-12-18), faisceau 0°.

    python kraft/bis/bilan_mesure.py donnees/terrain-2026-12-18/20261218-151424 [rapports/dev/img/bilan-mesure.png]
    SEQ=G60 KRAFT_NPY=chemin/NOM_..._256.npy python kraft/bis/bilan_mesure.py DOSSIER   (banc : autre séquence, autre fichier)

Mesures sur les données (aucune hypothèse) :
  1. niveaux ADC : crête, bruit par case (loin, sans écho), fuite émission -> réception, en dB pleine échelle d'un
     échantillon (ADC 12 bits, pleine échelle 2^11 ; voie somme). Ses données : même format (somme ch0 + ch1 de la
     Pluto, comptes ADC) d'après son Range_Doppler_Plot.py.
  2. fluctuation du fond selon la distance : profils cohérents (moyenne complexe des chirps) d'une scène fixe, sur
     plusieurs balayages/trames ; variance d'un balayage à l'autre rapportée à la variance de bruit attendue
     (bruit par case / nombre de chirps). 0 dB : limité par le bruit ; > 0 : fouillis qui fluctue (vent, feuillage).
     Kraft : ses 77 trames (le drone bouge : il pèse peu sur la variance des autres distances) ; nous : séquence f.
"""

from __future__ import annotations

import glob
import json
import os
import sys
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
sys.path.insert(0, str(ICI.parents[1] / "radar"))
from comparaison_kraft import DONNEES  # noqa: E402
from nos_donnees import fenetres, somme  # noqa: E402
from traitements import coherent as co  # noqa: E402

C = 3e8
FS_ADC = 2.0 ** 11


def db(x):
    return 10 * np.log10(np.maximum(x, 1e-30))


def profils_chirps(m: np.ndarray, tone: float, fs: float, nfft: int):
    """Chirps (n x L) -> (profil cohérent moyen, puissance moyenne par case, bruit par case d'un chirp)."""
    L = m.shape[1]
    w = np.hanning(L)
    sp = np.fft.fft(m * np.exp(-2j * np.pi * tone * np.arange(L) / fs) * w, nfft, axis=1) / np.sum(w)
    return sp.mean(0), np.mean(np.abs(sp) ** 2, 0), sp


def main() -> None:
    dossier = sys.argv[1]
    # ---------------- Kraft
    allk = np.load(DONNEES, mmap_mode="r")
    cfg = np.load(str(DONNEES)[:-4] + "_config.npy")
    fsk, tonek, bwk, rampk = cfg[0], cfg[1], cfg[4], cfg[5]
    slk = bwk / rampk
    nfk = 2048
    Rk = np.fft.fftfreq(nfk, 1 / fsk) * C / (2 * slk)
    cohk, powk, crk = [], [], []
    for i in range(allk.shape[0]):
        m = np.asarray(allk[i])
        c, p, sp = profils_chirps(m, tonek, fsk, nfk)
        cohk.append(c)
        powk.append(p)
        crk.append(np.max(np.abs(m)))
    cohk, powk = np.array(cohk), np.array(powk)
    nck = allk.shape[1]
    # ---------------- nous (séquence f, faisceau 0°)
    marks = [json.loads(l) for l in open(os.path.join(dossier, "marks.jsonl"), encoding="utf-8")]
    a, b = fenetres(marks)[os.environ.get("SEQ", "f")]  # SEQ : autre séquence (ex. banc, un gain RX par séquence)
    files = [f for f in sorted(glob.glob(os.path.join(dossier, "sweep_*.npz")))]
    meta = json.loads(str(np.load(files[0])["meta"]))
    fs, tone, ramp, bw, off = meta["sample_rate"], meta["tone_freq"], meta["ramp_time_s"], meta["bw"], meta["range_offset"]
    pc = co.Params(fs=fs, tone=tone, ramp_s=ramp, slope=bw / ramp, range_offset=0.0)
    nfn = 1024
    Rn = np.fft.fftfreq(nfn, 1 / fs) * C / (2 * (bw / ramp))
    cohn, pown, crn, ncn = [], [], [], []
    for f in files:
        z = np.load(f)
        t = z["t"]
        if not (t.min() >= a and t.max() <= b and len(t) == 7):
            continue
        k0 = int(np.argmin(np.abs(z["angle"])))
        x = somme(z["iq"][k0])
        deb, L, _ = co.debuts_montees(x, pc)
        m = x[deb[:, None] + np.arange(L)[None, :]]
        c, p, sp = profils_chirps(m, tone, fs, nfn)
        cohn.append(c)
        pown.append(p)
        crn.append(np.max(np.abs(z["iq"][k0])))
        ncn.append(len(deb))
    cohn, pown = np.array(cohn), np.array(pown)
    ncn = int(np.median(ncn))
    print(f"Kraft : {allk.shape[0]} trames x {nck} chirps x {allk.shape[2]} points ; nous (f, 0°) : {len(cohn)} balayages"
          f" x {ncn} montées x {L} points")

    def resume(nom, R, coh, pw, nch, cr, rmin_far, rmax_far):
        # bruit par case d'un chirp : puissance moyenne loin (sans écho), entre rmin_far et rmax_far
        far = (R > rmin_far) & (R < rmax_far)
        bruit = float(np.median(pw.mean(0)[far]))
        near = (R > -1) & (R < 3)
        fuite = float(pw.mean(0)[near].max())
        var = np.mean(np.abs(coh - coh.mean(0)) ** 2, 0)          # fluctuation d'un balayage à l'autre
        attendu = bruit / nch                                       # bruit d'une moyenne de nch chirps
        print(f"{nom:6s}: crête ADC {20 * np.log10(np.median(cr) / FS_ADC):6.1f} dBFS ; bruit par case (1 chirp) "
              f"{db(bruit) - db(FS_ADC ** 2):6.1f} dBFS ; fuite {db(fuite) - db(FS_ADC ** 2):6.1f} dBFS ; "
              f"fuite / bruit {db(fuite / bruit):5.1f} dB")
        return var / attendu, far

    vk, fark = resume("Kraft", Rk, cohk, powk, nck, crk, 150, 190)
    vn, farn = resume("nous", Rn, cohn, pown, ncn, crn, 150, 200)
    print("fluctuation du fond / bruit attendu (dB), médiane par tranche de distance (distances sans correction de câble) :")
    for lo, hi in ((5, 15), (15, 25), (25, 35), (35, 50), (50, 70), (70, 100), (150, 190)):
        mk = (Rk > lo) & (Rk < hi)
        mn = (Rn > lo) & (Rn < hi)
        print(f"   {lo:3d}-{hi:3d} m : Kraft {db(np.median(vk[mk])):5.1f} dB ; nous {db(np.median(vn[mn])):5.1f} dB")
    if len(sys.argv) > 2:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 2, figsize=(14, 5))
        ok = np.argsort(Rk)
        on = np.argsort(Rn)
        ax[0].plot(Rk[ok], db(powk.mean(0))[ok] - db(FS_ADC ** 2), "tab:red", lw=0.8, label="Kraft (avec ampli)")
        ax[0].plot(Rn[on], db(pown.mean(0))[on] - db(FS_ADC ** 2), "tab:blue", lw=0.8, label="nous (f, 0°)")
        ax[0].set(xlim=(-5, 200), xlabel="distance (m, sans correction de câble)", ylabel="dBFS par case (1 chirp)",
                  title="Puissance moyenne par case : fuite, échos fixes, bruit")
        ax[0].legend()
        ax[1].plot(Rk[ok], db(vk)[ok], "tab:red", lw=0.8, label="Kraft (77 trames)")
        ax[1].plot(Rn[on], db(vn)[on], "tab:blue", lw=0.8, label="nous (f, 23 balayages)")
        ax[1].axhline(0, color="k", lw=0.6)
        ax[1].set(xlim=(0, 200), xlabel="distance (m)", ylabel="dB au-dessus du bruit attendu",
                  title="Fluctuation du fond d'un balayage à l'autre (0 dB = limité par le bruit)")
        ax[1].legend()
        fig.tight_layout()
        fig.savefig(sys.argv[2], dpi=90)
        print("figure :", sys.argv[2])


if __name__ == "__main__":
    main()
