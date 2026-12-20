"""Phase A (A1 drone, A2 humain) : nos enregistrements du 2026-12-18 dans les quatre traitements.

    python kraft/bis/nos_donnees.py donnees/terrain-2026-12-18/20261218-151424 CACHE.npz [rapports/dev/img]

Pour chaque capture (séquence, balayage, angle), quatre profils de distance, chacun en dB au-dessus de son bruit CFAR
(CA, garde +-2 m, référence 6 m de chaque côté), remis sur un axe commun de 0 à 100 m (pas 0,25 m) :
  kraft     : ses fonctions (kraft_coeur : pulse_canceller 2 impulsions + freq_process sans écrêtage) sur la matrice
              des montées (découpe radar/traitements/coherent.py), max sur toutes les vitesses ;
  mti       : notre MTI tel que le serveur l'appelle (rd.mti_profile, nfft_d puissance de 2 >= rampes, notch 0,1 m/s
              comme pendant l'enregistrement) ;
  spectre   : le mode habituel du serveur (sources.phaser.spectrum_magnitude, Blackman, côté montant), fond = moyenne
              de la séquence f (champ vide du soir) soustrait en puissance + plancher médian (server.apply_bg) ;
  coherent  : radar/traitements/coherent.py, fond complexe = séquence f ;
  kraft+fond, mti+fond : les mêmes, moins le profil moyen de f en puissance + plancher médian (comme apply_bg du
              serveur quand un fond est enregistré en mode MTI) : retire ce qui bouge en permanence (raie parasite à
              18,3 kHz, feuillage).
Distances : toutes corrigées du même range_offset que le serveur (câble + range_corr).
Témoin : la séquence f (pour le cohérent, f contre son propre fond : optimiste).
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
from comparaison_kraft import ca_cfar  # noqa: E402
from kraft_coeur import Kraft  # noqa: E402
from traitements import coherent as co  # noqa: E402
from traitements import rd  # noqa: E402

C = 3e8
RG = np.arange(0.0, 100.0 + 1e-9, 0.25)    # axe commun (m)
METHODES = ("kraft", "mti", "spectre", "coherent", "kraft+fond", "mti+fond")
NCH = 54                                      # chirps par capture pour son code (54 ou 55 selon la capture)
# séquences : distance annoncée (m, oblique si altitude connue) ; None = trajectoire (l, m2, n)
SEQS = {"c": 10.0, "d": 20.0, "e": 40.0, "f": None, "g": float(np.hypot(30, 3.7)), "h": float(np.hypot(45, 3.7)),
        "i2": float(np.hypot(60, 3.7)), "k": float(np.hypot(20, 3.0)), "l": None, "m2": None, "n": None}


def fenetres(marks: list) -> dict:
    """Début et fin de chaque séquence : repère « X ... » puis « X fin » ; « annule » efface la séquence."""
    w: dict = {}
    for m in marks:
        mots = m["text"].split()
        s = mots[0]
        if len(mots) > 1 and mots[1].startswith("annul"):
            w.pop(s, None)
        elif mots[1:2] == ["fin"]:
            if s in w:
                w[s] = (w[s][0], m["t"])
        elif s not in w and "correction" not in m["text"]:
            w[s] = (m["t"], None)
    return {s: v for s, v in w.items() if v[1] is not None}


def snr(p: np.ndarray, r: np.ndarray) -> np.ndarray:
    """dB au-dessus du bruit CFAR, sur l'axe natif r (croissant), puis remis sur RG."""
    dr = float(np.median(np.diff(r)))
    s = 10 * np.log10(np.maximum(p, 1e-30) / np.maximum(ca_cfar(p, int(round(2 / dr)), int(round(6 / dr))), 1e-30))
    return np.interp(RG, r, s)


def calculer(dossier: str) -> dict:
    marks = [json.loads(l) for l in open(os.path.join(dossier, "marks.jsonl"), encoding="utf-8")]
    win = fenetres(marks)
    files = sorted(glob.glob(os.path.join(dossier, "sweep_*.npz")))
    meta = json.loads(str(np.load(files[0])["meta"]))
    fs, tone, ramp, bw, off = meta["sample_rate"], meta["tone_freq"], meta["ramp_time_s"], meta["bw"], meta["range_offset"]
    slope = bw / ramp
    rf = meta["output_freq"] - meta["center_freq"] + bw / 2
    lam = C / rf
    pc = co.Params(fs=fs, tone=tone, ramp_s=ramp, slope=slope, range_offset=off)
    n = len(np.load(files[0])["iq"][0, 0, 0])
    n_ramps = max(2, int(n / (ramp * fs)))
    pm = rd.RDParams(fs=fs, tone=tone, ramp_s=ramp, slope=slope, range_offset=off,
                     nfft_d=max(32, 1 << int(np.ceil(np.log2(n_ramps)))), notch_mps=0.1, lam=lam)
    # son code : numpy global num_chirps / num_samples fixés par la forme de la matrice
    deb0, long0, _ = co.debuts_montees(somme(np.load(files[0])["iq"][3]), pc)
    cfgK = np.array([fs, tone, rf, NCH, bw, ramp, 2 * ramp * 1e3])
    K = Kraft(np.zeros((1, NCH, long0), complex), cfgK, {"min_scale": -1e9, "max_scale": 1e9})
    fK = np.fft.fftshift(np.fft.fftfreq(long0, 1 / fs))
    RK = (fK - tone) * C / (2 * slope) - off
    oK = np.argsort(RK)
    ts = {f: np.load(f)["t"] for f in files}
    cap: dict = {}
    for s in SEQS:
        a, b = win[s]
        sel = [f for f in files if ts[f].min() >= a and ts[f].max() <= b and len(ts[f]) == 7]
        cap[s] = sel
    # fonds de f (spectre : puissance moyenne ; cohérent : Fond complexe), par angle
    f_iq = [np.load(f)["iq"] for f in cap["f"]]
    spec_f = np.array([[spectre(iq[k], pc) for k in range(7)] for iq in f_iq])
    bg_spec = spec_f.mean(0)
    fond = co.Fond([[co.profil(somme(iq[k]), pc)[0] for iq in f_iq] for k in range(7)], pc, 100.0)
    fL = np.fft.fftshift(np.fft.fftfreq(n, 1 / fs))
    RL = (fL - tone) * C / (2 * slope) - off
    up = fL > tone
    Rc = pc.ranges()
    posc = np.flatnonzero(np.fft.fftfreq(pc.nfft) >= 0)
    posc = posc[np.argsort(Rc[posc])]
    out: dict = {"RG": RG, "angles": None}
    brut: dict = {}
    for s, sel in cap.items():
        res = np.zeros((len(sel), 7, len(METHODES), len(RG)), np.float32)
        bk = np.full((len(sel), 7, long0), np.nan)
        bm = None
        tt = np.zeros(len(sel))
        for j, f in enumerate(sel):
            z = np.load(f)
            out["angles"] = z["angle"]
            tt[j] = float(z["t"].mean())
            for k in range(7):
                x = somme(z["iq"][k])
                # son code
                deb, long, _ = co.debuts_montees(x, pc)
                if long != long0 or len(deb) < NCH:
                    res[j, k, 0] = np.nan
                else:
                    m = x[deb[:NCH, None] + np.arange(long)[None, :]]
                    c2, _ = K.ns["pulse_canceller"](m)
                    c2[-1:, :] = 0
                    img = 10 ** (2 * K.ns["freq_process"](c2))       # (distance, vitesse), puissance
                    bk[j, k] = img.max(1)[oK]
                    res[j, k, 0] = snr(bk[j, k], RK[oK])
                # notre MTI (serveur)
                prof, rr, _ = rd.mti_profile(x, pm)
                if bm is None:
                    bm = np.zeros((len(sel), 7, len(prof)))
                bm[j, k] = prof
                res[j, k, 1] = snr(prof, rr)
                # notre spectre (serveur, fond f)
                p = spectre(z["iq"][k], pc)
                p = np.maximum(p - bg_spec[k], 0) + np.median(bg_spec[k])
                res[j, k, 2] = snr(p[up], RL[up])
                # notre cohérent (fond f)
                res[j, k, 3] = snr(fond.changement(co.profil(x, pc)[0], k)[posc], Rc[posc])
        out[s] = res
        out["t_" + s] = tt
        brut[s] = (bk, bm, rr)
        print(f"séquence {s} : {len(sel)} balayages", flush=True)
    bgk = np.nanmean(brut["f"][0], 0)
    bgm = np.mean(brut["f"][1], 0)
    for s in cap:
        bk, bm, rr = brut[s]
        for j in range(len(bk)):
            for k in range(7):
                if np.isfinite(bk[j, k]).all():
                    out[s][j, k, 4] = snr(np.maximum(bk[j, k] - bgk[k], 0) + np.median(bgk[k]), RK[oK])
                else:
                    out[s][j, k, 4] = np.nan
                out[s][j, k, 5] = snr(np.maximum(bm[j, k] - bgm[k], 0) + np.median(bgm[k]), rr)
    return out


def somme(iq_angle: np.ndarray) -> np.ndarray:
    x = iq_angle[0].astype(np.float64)
    return (x[0, :, 0] + 1j * x[0, :, 1]) + (x[1, :, 0] + 1j * x[1, :, 1])


def spectre(iq_angle: np.ndarray, pc) -> np.ndarray:
    """Puissance du spectre du serveur (sources.phaser.spectrum_magnitude : Blackman, voie somme, fftshift)."""
    x = somme(iq_angle)
    w = np.blackman(len(x))
    return (np.abs(np.fft.fftshift(np.fft.fft(x * w))) / np.sum(w) / 2**11) ** 2


def resume(d: dict) -> list:
    """Par séquence à distance fixe : niveau dans la fenêtre [R-4, R+2] m, angles -8..+8, contre le témoin f."""
    lignes = []
    ang = d["angles"]
    ka = np.flatnonzero(np.abs(ang) <= 8.01)
    for s, R in SEQS.items():
        if R is None:
            continue
        w = (RG >= R - 4) & (RG <= R + 2)
        for mi, m in enumerate(METHODES):
            x = d[s][:, ka, mi][:, :, w].max(axis=(1, 2))           # meilleur niveau du balayage dans la fenêtre
            t = d["f"][:, ka, mi][:, :, w].max(axis=(1, 2))
            lignes.append((s, R, m, float(np.nanmedian(x)), float(np.nanmean(x > 10) * 100),
                           float(np.nanmedian(t)), float(np.nanmean(t > 10) * 100)))
    return lignes


def figures(d: dict, dossier_img: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    a0 = int(np.argmin(np.abs(d["angles"])))
    for groupe, seqs in (("drone", ("g", "h", "i2", "k", "l", "m2", "n", "f")), ("humain", ("c", "d", "e", "f"))):
        fig, axs = plt.subplots(len(METHODES), len(seqs), figsize=(2.6 * len(seqs), 16), sharex=True)
        for ci, s in enumerate(seqs):
            for mi, m in enumerate(METHODES):
                ax = axs[mi, ci]
                img = d[s][:, :, mi, :].max(axis=1) if s == "n" else d[s][:, a0, mi, :]
                im = ax.imshow(np.nan_to_num(img, nan=0), aspect="auto", origin="lower", vmin=0, vmax=20, cmap="viridis",
                               extent=[RG[0], RG[-1], 0, len(img)])
                if SEQS[s]:
                    ax.axvline(SEQS[s], color="w", ls=":", lw=1)
                if mi == 0:
                    ax.set_title(f"{s}" + (f" ({SEQS[s]:.0f} m)" if SEQS[s] else (" (vide)" if s == "f" else "")))
                if ci == 0:
                    ax.set_ylabel(f"{m}\nbalayage")
                if mi == len(METHODES) - 1:
                    ax.set_xlabel("distance (m)")
        fig.suptitle(f"Nos données du 2026-12-18 ({groupe}), faisceau 0° (n : max sur les angles) : dB au-dessus du bruit "
                     "CFAR, 0 à 20 dB ; pointillés : distance annoncée", fontsize=10)
        fig.colorbar(im, ax=axs, shrink=0.6, label="dB")
        p = os.path.join(dossier_img, f"nos-donnees-{groupe}.png")
        fig.savefig(p, dpi=80)
        print("figure :", p)


def main() -> None:
    dossier, cache = sys.argv[1], sys.argv[2]
    if os.path.exists(cache):
        d = dict(np.load(cache))
    else:
        d = calculer(dossier)
        np.savez_compressed(cache, **d)
    print("séquence  R (m)  traitement | niveau médian (dB) | balayages > 10 dB | témoin f : médian, > 10 dB")
    for s, R, m, med, pct, tmed, tpct in resume(d):
        print(f"  {s:3s}  {R:5.1f}  {m:9s} | {med:6.1f}            | {pct:4.0f} %              | {tmed:6.1f}, {tpct:4.0f} %")
    if len(sys.argv) > 3:
        figures(d, sys.argv[3])


if __name__ == "__main__":
    main()
