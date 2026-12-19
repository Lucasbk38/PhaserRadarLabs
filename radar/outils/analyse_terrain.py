#!/usr/bin/env python3
"""Analyse d'une session enregistrée par server.py --record (un dossier : sweep_*.npz + marks.jsonl).

Pour chaque séquence repérée (« c humain 10 m 0 deg » ... « c fin ») : spectre de chaque faisceau (somme des deux
voies, fenêtre de Hann, sans fond ni CFAR), moyenné sur les balayages de la séquence, puis comparé au champ vide
(séquences dont le repère contient « vide »), case par case. On cherche, autour de la distance annoncée par le
repère, la case et le faisceau où la séquence dépasse le plus le champ vide (« excès », dB), et sur combien de
balayages cet excès dépasse 6 dB (au faisceau retenu).

  python radar/outils/analyse_terrain.py donnees/terrain-2026-12-18/20261218-151424
  python radar/outils/analyse_terrain.py <dossier> --suivi "m2"     # suivi balayage par balayage (approche, latéral)

Les niveaux sont en dB pleine échelle de l'ADC (dBFS, puissance par case de FFT) : comparables entre séquences
d'une même session (gains fixes), pas avec l'affichage de la page (autre normalisation).
"""
from __future__ import annotations
import argparse, glob, json, os, re
import numpy as np

C = 299792458.0
SKIP = ("annule", "correction")


def load(sess: str):
    files = sorted(glob.glob(os.path.join(sess, "sweep_*.npz")))
    meta = json.loads(str(np.load(files[0])["meta"]))
    marks = [json.loads(l) for l in open(os.path.join(sess, "marks.jsonl"), encoding="utf-8")]
    return files, meta, marks


def axis(meta: dict, n: int):
    fs, tone = meta["sample_rate"], meta["tone_freq"]
    slope = meta["bw"] / meta["ramp_time_s"]
    f = np.fft.fftfreq(n, 1 / fs)
    r = (f - tone) * C / (2 * slope) - meta["range_offset"]
    return r


def spectra(path: str, win: np.ndarray):
    """Puissance (linéaire, pleine échelle = 1) par faisceau : (n_beams, n), plus t moyen et angles."""
    z = np.load(path)
    iq = z["iq"].astype(np.float32)                 # (beams, reads, 2 voies, n, I/Q)
    x = (iq[..., 0] + 1j * iq[..., 1]).sum(axis=2)  # somme des 2 voies : (beams, reads, n)
    X = np.fft.fft(x * win, axis=-1)
    p = (np.abs(X) ** 2).mean(axis=1) / (2 * 2048 * win.sum()) ** 2
    return p, float(z["t"].mean()), z["angle"]


def segments(marks: list) -> list:
    out = []
    for k, m in enumerate(marks):
        txt = m["text"]
        if txt.endswith(" fin") or any(s in txt for s in SKIP):
            continue
        if k + 1 < len(marks) and "annule" in marks[k + 1]["text"]:
            continue  # séquence annulée juste après
        t1 = marks[k + 1]["t"] if k + 1 < len(marks) else m["t"] + 45
        out.append((txt, m["t"], t1))
    return out


def expected_range(txt: str):
    m = re.search(r"(\d+)\s*-\s*(\d+)\s*m", txt)
    if m:
        return float(m.group(1)), float(m.group(2))
    m = re.search(r"(\d+)\s*a\s*(\d+)\s*m", txt)
    if m:
        a, b = sorted((float(m.group(1)), float(m.group(2))))
        return a, b
    m = re.search(r"(\d+(?:\.\d+)?)\s*m\b", txt)
    return (float(m.group(1)) - 3, float(m.group(1)) + 3) if m else None


def db(x):
    return 10 * np.log10(np.maximum(x, 1e-20))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("--suivi", default=None, help="préfixe de repère : suivi balayage par balayage")
    a = ap.parse_args()
    files, meta, marks = load(a.session)
    s = meta["settings"]
    n = int(s["n_samples"])
    win = np.hanning(n).astype(np.float32)
    r = axis(meta, n)
    print(f"session {os.path.basename(a.session.rstrip('/'))} : {len(files)} balayages ; {s['bw_mhz']:g} MHz, {n} éch., "
          f"pas {s['scan_step']:g}° ({s['scan_start']:g}..{s['scan_stop']:g}), RX {s['rx_gain']} dB, TX {s['tx_gain']} dB, "
          f"éléments {s['elem_gain']}, correction distance {s['range_corr']} m (décalage total {meta['range_offset']:.2f} m)")
    segs = segments(marks)
    keep = (r > 2) & (r < 105)
    rr = r[keep]
    P, T, ANG = [], [], None
    n_beams = len(np.arange(s["scan_start"], s["scan_stop"] + 1e-6, s["scan_step"]))
    partial = 0
    for f in files:
        p, t, ang = spectra(f, win)
        if p.shape != (n_beams, n):
            partial += 1  # balayage incomplet (fond, changement de réglage, arrêt) : écarté
            continue
        P.append(p[:, keep].astype(np.float32)); T.append(t); ANG = ang
    P, T = np.array(P), np.array(T)  # (sweeps, beams, cases de 2 à 105 m)
    print(f"{len(P)} balayages complets ({n_beams} faisceaux), {partial} incomplets écartés")
    idx = {txt: (T >= t0) & (T < t1) for txt, t0, t1 in segs}
    empty = [txt for txt in idx if "vide" in txt]
    E = np.mean([P[idx[t]].mean(0) for t in empty], axis=0)  # (beams, n)
    floor = db(np.median(E[:, rr > 60]))
    print(f"champ vide de référence : {', '.join(empty)} ; niveau médian au-delà de 60 m : {floor:.1f} dBFS")
    if a.suivi:
        for txt in idx:
            if not txt.startswith(a.suivi):
                continue
            rng = expected_range(txt) or (5, 100)
            w = (rr >= rng[0] - 3) & (rr <= rng[1] + 3)
            print(f"\nsuivi « {txt} » ({rng[0]:g}-{rng[1]:g} m)")
            t0 = T[idx[txt]][0]
            for k in np.flatnonzero(idx[txt]):
                ex = db(P[k][:, w]) - db(E[:, w])
                b, j = np.unravel_index(np.argmax(ex), ex.shape)
                print(f"  t+{T[k] - t0:5.1f} s  faisceau {ANG[b]:+5.0f}°  {rr[w][j]:6.1f} m  excès {ex[b, j]:5.1f} dB  "
                      f"niveau {db(P[k][b, w][j]):6.1f} dBFS")
        return
    print("\n| séquence | balayages | zone cherchée | faisceau | distance | niveau (dBFS) | champ vide (dBFS) | excès (dB) | balayages > 6 dB | à 0° : distance, excès |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for txt, t0, t1 in segs:
        sel = idx[txt]
        if "vide" in txt or "fond" in txt or not sel.any():
            print(f"| {txt} | {int(sel.sum())} | — | — | — | — | — | — | — | — |")
            continue
        b0 = int(np.argmin(np.abs(ANG)))  # faisceau 0° (axe)
        rng = expected_range(txt) or (5, 100)
        w = (rr >= rng[0] - 1) & (rr <= rng[1] + 2.5)
        S = P[sel].mean(0)
        ex = db(S[:, w]) - db(E[:, w])
        b, j = np.unravel_index(np.argmax(ex), ex.shape)
        jj = np.flatnonzero(w)[j]
        lo, hi = max(jj - 3, 0), jj + 4
        per = db(P[sel][:, b, lo:hi].max(-1)) - db(E[b, lo:hi].max())
        print(f"| {txt} | {int(sel.sum())} | {rng[0]:g}–{rng[1]:g} m | {ANG[b]:+.0f}° | {rr[jj]:.1f} m | {db(S[b, jj]):.1f} | "
              f"{db(E[b, jj]):.1f} | {ex[b, j]:.1f} | {int((per > 6).sum())}/{int(sel.sum())} | "
              f"{rr[w][np.argmax(ex[b0])]:.1f} m, {ex[b0].max():.1f} dB |")


if __name__ == "__main__":
    main()
