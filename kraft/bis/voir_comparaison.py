"""Voir de ses yeux : ses données, son traitement et les nôtres, trame par trame (fenêtre matplotlib, en boucle).

    python kraft/bis/voir_comparaison.py            # Espace : pause ; flèches gauche/droite : trame précédente/suivante

En haut à gauche : son image distance-vitesse (MTI 2 impulsions, son écrêtage min_scale=4 / max_scale=6, comme sa
fenêtre). En haut à droite : la même chose avec notre MTI (radar/traitements/rd.py, mti_rampes, le code du serveur).
En bas à gauche : profil de distance de chaque traitement, en dB au-dessus du bruit CFAR (seuil 10 dB en noir) ;
le trait vertical gris est la position du drone lue sur son image. En bas à droite : niveau du drone, trame par trame.
Calculs identiques à comparaison_kraft.py (rapport rapports/dev/kraft-comparaison.md).
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI))
sys.path.insert(0, str(ICI.parents[1] / "radar"))
from comparaison_kraft import BIAIS_DB, DONNEES, R_MAX, R_MIN, ca_cfar  # noqa: E402
from kraft_coeur import Kraft  # noqa: E402
from traitements import coherent as co  # noqa: E402
from traitements import rd  # noqa: E402


def snr_db(p: np.ndarray, dr: float) -> np.ndarray:
    g, r = int(round(2.0 / dr)), int(round(6.0 / dr))
    return 10 * np.log10(np.maximum(p, 1e-30) / np.maximum(ca_cfar(p, g, r), 1e-30))


def main() -> None:
    print("calcul des 77 trames (quelques secondes)...")
    k = Kraft.depuis_fichier(DONNEES)
    ax = k.ax
    nt, nc, ns = k.all_data.shape
    fs, tone = ax.sample_rate, ax.signal_freq
    fK = np.fft.fftshift(np.fft.fftfreq(ns, 1 / fs))
    RK = (fK - tone) * 3e8 / (2 * ax.slope)
    vK = np.linspace(-ax.max_doppler_vel, ax.max_doppler_vel, nc)
    p = co.Params(fs=fs, tone=tone, ramp_s=ax.ramp_time_s, slope=ax.slope, range_offset=0.0, nfft=2048)
    pm = rd.RDParams(fs=fs, tone=tone, ramp_s=ax.ramp_time_s, slope=ax.slope, range_offset=0.0, nfft_d=nc,
                     notch_mps=0.5, lam=ax.wavelength)
    RC = p.ranges()
    pos = np.flatnonzero(np.fft.fftfreq(p.nfft) >= 0)
    pos = pos[np.argsort(RC[pos])]
    Rp = RC[pos]
    dr = abs(RC[1] - RC[0])
    mix = np.exp(-2j * np.pi * tone * np.arange(ns) / fs) * np.hanning(ns)
    img_k, img_m, prof_c, prof_s, prof_m = [], [], [], [], []
    for i in range(nt):
        img_k.append(k.trame(i))                            # son image, son écrêtage
        sp = np.fft.fft(np.asarray(k.all_data[i]) * mix, p.nfft, axis=1)
        P, fd = rd.mti_rampes(sp, ax.PRI, pm)
        img_m.append(10 * np.log10(np.maximum(P[:, pos], 1e-30)))
        prof_m.append(P.max(0)[pos])
        prof_c.append(sp.mean(0))
        prof_s.append(np.mean(np.abs(sp) ** 2, 0)[pos])
    vM = fd * ax.wavelength / 2
    prof_s = np.array(prof_s)
    bg_s = prof_s.mean(0)
    fond = co.Fond([prof_c], p, R_MAX)
    courbes = {"Kraft (sa colonne de vitesse)": [], "notre MTI": [], "notre spectre": [], "notre cohérent": []}
    vrai, niv = [], {n: [] for n in courbes}
    for i in range(nt):
        lin = 10 ** (2 * k.brut(i))
        band = (RK > R_MIN) & (RK < R_MAX)
        mob = (np.abs(vK) > 0.5) & (np.abs(vK) < 0.9 * ax.max_doppler_vel)
        sub = lin[np.ix_(band, mob)]
        a, b = np.unravel_index(np.argmax(sub), sub.shape)
        r_v = float(RK[band][a])
        vrai.append((r_v, float(vK[mob][b])))
        oK = np.argsort(RK)
        cK = snr_db(lin[:, np.flatnonzero(mob)[b]][oK], abs(RK[1] - RK[0]))
        prof = {"Kraft (sa colonne de vitesse)": (RK[oK], cK),
                "notre MTI": (Rp, snr_db(prof_m[i], dr)),
                "notre spectre": (Rp, snr_db(np.maximum(prof_s[i] - bg_s, 0) + np.median(bg_s), dr)),
                "notre cohérent": (Rp, snr_db(fond.changement(prof_c[i], 0)[pos], dr))}
        for n, (r, s) in prof.items():
            courbes[n].append((r, s))
            près = (r > R_MIN) & (np.abs(r - r_v) <= 1.0)
            niv[n].append(float(s[près].max()))
    cols = {"Kraft (sa colonne de vitesse)": "tab:red", "notre MTI": "tab:purple", "notre spectre": "tab:blue",
            "notre cohérent": "tab:green"}

    fig, axs = plt.subplots(2, 2, figsize=(14, 9))
    aK, aM, aP, aN = axs[0, 0], axs[0, 1], axs[1, 0], axs[1, 1]
    imK = aK.imshow(img_k[0], aspect="auto", extent=ax.extent, origin="lower", cmap="inferno")  # comme sa fenêtre
    aK.set(xlim=(-12, 12), ylim=(0, 120), xlabel="Velocity [m/s]", ylabel="Range [m]", title="Kraft : son image (son code)")
    hi = max(float(np.percentile(np.array(img_m), 99.9)), -200)
    imM = aM.imshow(img_m[0].T, aspect="auto", origin="lower", cmap="inferno", vmin=hi - 30, vmax=hi,
                    extent=[vM.min(), vM.max(), Rp.min(), Rp.max()])
    aM.set(xlim=(-12, 12), ylim=(0, 120), xlabel="vitesse (m/s)", ylabel="distance (m)",
           title="Notre MTI (rd.mti_rampes, code du serveur), 30 dB d'échelle")
    mk = [aK.plot([], [], "o", mfc="none", mec="cyan", ms=14)[0], aM.plot([], [], "o", mfc="none", mec="cyan", ms=14)[0]]
    lignes = {n: aP.plot([], [], color=c, lw=1, label=n)[0] for n, c in cols.items()}
    vl = aP.axvline(0, color="0.5", lw=6, alpha=0.4)
    aP.axhline(BIAIS_DB, color="k", lw=0.8)
    aP.set(xlim=(0, 120), ylim=(-10, 35), xlabel="distance (m)", ylabel="dB au-dessus du bruit CFAR",
           title="Profils de distance (gris : drone ; noir : seuil 10 dB)")
    aP.legend(loc="upper right", fontsize=8)
    for n, c in cols.items():
        aN.plot(niv[n], ".-", color=c, lw=0.8, ms=3, label=n)
    aN.axhline(BIAIS_DB, color="k", lw=0.8)
    cur = aN.axvline(0, color="k", lw=1)
    aN.set(xlabel="trame", ylabel="niveau du drone (dB au-dessus du bruit)", title="Niveau du drone, trame par trame")
    aN.legend(fontsize=8)
    titre = fig.suptitle("")
    etat = {"i": 0, "pause": False}

    def dessiner(i: int) -> None:
        imK.set_data(img_k[i])
        imM.set_data(img_m[i].T)
        r_v, v_v = vrai[i]
        for m in mk:
            m.set_data([v_v], [r_v])
        for n, (r, s) in zip(courbes, [courbes[n][i] for n in courbes]):
            lignes[n].set_data(r, s)
        vl.set_xdata([r_v, r_v])
        cur.set_xdata([i, i])
        titre.set_text(f"trame {i}/{nt - 1} : drone (pic de son image) à {r_v:.1f} m, {v_v:+.1f} m/s"
                       f"{'   [pause]' if etat['pause'] else ''}")
        fig.canvas.draw_idle()

    def touche(ev) -> None:
        if ev.key == " ":
            etat["pause"] = not etat["pause"]
        elif ev.key == "right":
            etat["i"] = (etat["i"] + 1) % nt
        elif ev.key == "left":
            etat["i"] = (etat["i"] - 1) % nt
        dessiner(etat["i"])

    fig.canvas.mpl_connect("key_press_event", touche)
    fig.tight_layout()
    print("Espace : pause ; flèches : trame par trame ; fermer la fenêtre pour arrêter")
    while plt.fignum_exists(fig.number):
        dessiner(etat["i"])
        plt.pause(0.25)
        if not etat["pause"]:
            etat["i"] = (etat["i"] + 1) % nt


if __name__ == "__main__":
    main()
