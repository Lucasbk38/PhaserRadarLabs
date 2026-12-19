"""Humain à 10 / 20 / 40 m (terrain du 2026-12-18) par détection de changement COHÉRENTE contre le champ vide f.

    python kraft/bis/humain_coherent.py donnees/terrain-2026-12-18/20261218-151424 rapports/dev/img/humain-coherent.png

1. profils complexes de chaque capture (coherent.Profileur : montées découpées, moyenne cohérente) ;
2. alignement en phase de chaque profil sur la moyenne de f (phase a + b * case, sur les cases fortes) ;
3. changement d'un balayage = |profil - moyenne de f|^2 / variance de f à cette distance (lissée) :
   0 dB = fluctuation normale du champ vide ; un écho fixe s'annule, un humain (présent, qui respire) ressort.
Témoin : f contre lui-même (chaque balayage contre la moyenne des autres).
"""

from __future__ import annotations

import glob
import json
import os
import sys

import numpy as np
from scipy.ndimage import uniform_filter1d

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coherent import Profileur, aligner  # noqa: E402

SEQS = {"c": 10, "d": 20, "e": 40, "f": None}


def fenetres(marks: list[dict]) -> dict:
    w = {}
    for m in marks:
        mots = m["text"].split()
        s = mots[0]
        if s not in SEQS:
            continue
        if mots[1:2] == ["fin"]:
            w[s] = (w[s][0], m["t"])
        elif s not in w:
            w[s] = (m["t"], None)
    return w


def profils(dossier: str):
    marks = [json.loads(l) for l in open(os.path.join(dossier, "marks.jsonl"), encoding="utf-8")]
    files = sorted(glob.glob(os.path.join(dossier, "sweep_*.npz")))
    meta = json.loads(str(np.load(files[0])["meta"]))
    P = Profileur(meta)
    ts = {}
    for f in files:
        t = np.load(f)["t"]
        ts[f] = (t.min(), t.max())
    out, ang = {}, None
    for s, (a, b) in fenetres(marks).items():
        pr = []
        for f in files:
            if ts[f][0] >= a and ts[f][1] <= b:
                z = np.load(f)
                if len(z["angle"]) == 7:
                    ang = z["angle"]
                    pr.append([P.profil(z["iq"][k]) for k in range(7)])
        out[s] = np.array(pr)
    return P.dist - P.off, ang, out


def changements(R, prof):
    band = (R > 3) & (R < 60)
    al = {s: np.empty_like(v) for s, v in prof.items()}
    for a in range(prof["f"].shape[1]):
        ref = prof["f"][0, a]
        for _ in range(3):
            pw = np.abs(ref) ** 2
            cases = np.flatnonzero(band & (pw > np.percentile(pw[band], 80)))
            ref = np.array([aligner(p, ref, cases) for p in prof["f"][:, a]]).mean(0)
        for s in prof:
            al[s][:, a] = [aligner(p, ref, cases) for p in prof[s][:, a]]
    f = al["f"]
    Mf = f.mean(0)
    vf = uniform_filter1d(np.mean(np.abs(f - Mf) ** 2, 0), 9, axis=1)
    T = {}
    for s, x in al.items():
        if s == "f":
            T[s] = np.array([np.abs(x[i] - np.delete(x, i, 0).mean(0)) ** 2 for i in range(len(x))]) / vf
        else:
            T[s] = np.abs(x - Mf) ** 2 / vf
    return T


def main():
    dossier, png = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
    R, ang, prof = profils(dossier)
    T = changements(R, prof)
    a0 = int(np.argmin(np.abs(ang)))
    print("Changement moyen à 0° (dB au-dessus des fluctuations du champ vide) et % de balayages > 6 dB")
    for s, rv in SEQS.items():
        if rv is None:
            continue
        for s2 in SEQS:
            m = (R > rv - 4.5) & (R < rv + 0.5)
            t = T[s2][:, a0][:, m]
            j = int(np.argmax(t.mean(0)))
            print(f"  fenêtre humain {s} ({rv - 4.5:.0f}-{rv + 0.5:.0f} m) dans {s2} : "
                  f"{10 * np.log10(t.mean(0)[j]):5.1f} dB à {R[m][j]:4.1f} m, "
                  f"{100 * (t[:, j] > 10 ** 0.6).mean():3.0f} %")
    if png:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        m = (R > 4) & (R < 55)
        o = np.argsort(R[m])
        fig, ax = plt.subplots(1, 5, figsize=(20, 5), gridspec_kw={"width_ratios": [2.2, 1, 1, 1, 1]})
        cols = {"c": "tab:blue", "d": "tab:orange", "e": "tab:green", "f": "0.5"}
        for s in SEQS:
            ax[0].plot(R[m][o], 10 * np.log10(T[s][:, a0][:, m].mean(0))[o], color=cols[s],
                       label=f"{s} : humain {SEQS[s]} m" if SEQS[s] else "f : vide (témoin)")
        for s, rv in SEQS.items():
            if rv:
                ax[0].axvline(rv, color=cols[s], ls=":", lw=1)
        ax[0].axhline(6, color="k", lw=0.5)
        ax[0].set(xlabel="distance (m)", ylabel="changement moyen contre le vide f (dB)",
                  title="Faisceau 0° : changement cohérent moyen (pointillés : distance annoncée)")
        ax[0].legend()
        for k, s in enumerate(SEQS):
            im = ax[k + 1].imshow(10 * np.log10(T[s][:, a0][:, m][:, o] + 1e-3), aspect="auto", origin="lower",
                                  extent=[R[m][o][0], R[m][o][-1], 0, len(T[s])], vmin=0, vmax=20, cmap="viridis")
            ax[k + 1].set(title=f"{s} : 0°, balayage par balayage", xlabel="distance (m)")
        ax[1].set_ylabel("balayage (1,3 s)")
        fig.colorbar(im, ax=ax[4], label="dB")
        fig.tight_layout()
        fig.savefig(png, dpi=90)
        print("figure :", png)


if __name__ == "__main__":
    main()
