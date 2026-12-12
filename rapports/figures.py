# -*- coding: utf-8 -*-
"""Figures du rapport 01-web-scan-problemes.md (architecture web_scan : RAM ADAR1000 + serveur sur le Pi).

Lancer : ~/miniforge3/envs/phaser/bin/python figures.py
Toutes les valeurs numeriques citees dans le rapport sont imprimees sur la sortie standard.
"""
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
FIG = os.path.join(HERE, "fig")
os.makedirs(FIG, exist_ok=True)

plt.rcParams.update({
    "figure.dpi": 100, "savefig.dpi": 150, "font.size": 10,
    "axes.grid": True, "grid.alpha": 0.3, "axes.titlesize": 11,
    "legend.fontsize": 9, "axes.prop_cycle": plt.cycler(color=plt.cm.tab10.colors),
})
C = plt.cm.tab10.colors  # palette tab10 (adaptee aux daltoniens)

# ---------------------------------------------------------------- constantes
c0 = 299792458.0
d = 0.014                 # pas du reseau [m]
NEL = 8
L = NEL * d               # ouverture [m]
F0 = 10.15e9              # centre de bande (steering) [Hz]
FLO, FHI = 9.9e9, 10.4e9
PH_STEP = 360.0 / 128.0   # 2.8125 deg
BLACK = np.array([8, 34, 84, 127, 127, 84, 34, 8], float)
HAMM = np.array([10, 32, 82, 121, 121, 82, 32, 10], float)
UNI = np.full(8, 127.0)
PCAL = np.array([0, -14, -65, -73, 104, 98, 73, 121], float)
GCAL = np.array([0.84, 0.82, 0.85, 0.92, 0.81, 0.80, 0.80, 1.0])
T_RAMP = 500e-6
B_CHIRP = 500e6
FS = 600e3
NFFT = 4096
T_BUF = NFFT / FS
K_EL = np.arange(NEL)

def sv(name):
    print("  %s" % name)

def save(fig, name):
    path = os.path.join(FIG, name)
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("[fig] " + name)

def lam(f):
    return c0 / f

# ---------------------------------------------------------------- reseau
def af(theta_deg, f, amp, phase_deg):
    """Facteur de reseau complexe (8 elements, pas d, frequence f)."""
    th = np.radians(np.atleast_1d(theta_deg))
    k0 = 2 * np.pi * f / c0
    steer = np.exp(1j * k0 * d * np.outer(np.sin(th), K_EL))
    w = amp * np.exp(1j * np.radians(phase_deg))
    return steer @ w

def weights(theta0, taper, quant=True, f_steer=F0, perr=None, gerr=None):
    """Poids EFFECTIFS (amplitude, phase) vus dans l'air pour une direction theta0.
    Commande : psi = -k*dphi - phi_cal (compense l'offset mesure), quantifiee sur 7 bits ;
    l'element ajoute +phi_cal. Gain : code entier = round(taper*gcal), gain effectif = code/gcal."""
    dphi = 360.0 * d * np.sin(np.radians(theta0)) * f_steer / c0
    psi = -K_EL * dphi - PCAL
    a = taper.copy()
    if quant:
        psi = np.round(psi / PH_STEP) * PH_STEP
        a = np.round(taper * GCAL) / GCAL
    ph = psi + PCAL
    if perr is not None:
        ph = ph + perr
    if gerr is not None:
        a = a * (1 + gerr)
    return a / a.max(), ph

TH = np.linspace(-90, 90, 9001)

def pat_db(theta0, taper, f=F0, quant=True, f_steer=F0, perr=None, gerr=None, grid=TH):
    a, ph = weights(theta0, taper, quant, f_steer, perr, gerr)
    p = np.abs(af(grid, f, a, ph)) ** 2
    return 10 * np.log10(np.maximum(p, 1e-12) / (a.sum() ** 2))

def hpbw(theta0, taper, f=F0, quant=False, strict=False):
    g = np.linspace(theta0 - 60, theta0 + 60, 24001)
    g = g[(g > -89.9) & (g < 89.9)]
    p = pat_db(theta0, taper, f, quant, grid=g)
    i0 = np.argmax(p)
    thr = p[i0] - 3.0
    i = i0
    while i > 0 and p[i] > thr:
        i -= 1
    j = i0
    while j < len(p) - 1 and p[j] > thr:
        j += 1
    if g[j] > 85.0 or g[i] < -85.0:   # un point -3 dB est quasi hors de l'espace visible (u -> 1)
        if strict:
            return np.nan, g[i0]
        if g[j] > 85.0:                 # sinon : double de la demi-largeur du cote visible
            return 2 * (g[i0] - g[i]), g[i0]
        return 2 * (g[j] - g[i0]), g[i0]
    return g[j] - g[i], g[i0]

def sidelobe_level(theta0, taper, quant=False, perr=None, gerr=None):
    p = pat_db(theta0, taper, quant=quant, perr=perr, gerr=gerr)
    i0 = np.argmax(p)
    i = i0
    while i > 0 and p[i - 1] <= p[i]:
        i -= 1
    j = i0
    while j < len(p) - 1 and p[j + 1] <= p[j]:
        j += 1
    rest = np.concatenate([p[:i], p[j + 1:]])
    return rest.max() - p[i0], p[i0]

NUM = {}
print("=== Reseau ===")
print("lambda(F0)=%.2f mm, d/lambda(F0)=%.3f ; d/lambda(10.4 GHz)=%.3f ; d/lambda(9.9)=%.3f"
      % (lam(F0) * 1e3, d / lam(F0), d * 10.4e9 / c0, d * 9.9e9 / c0))
print("L=%.0f mm, 2L^2/lambda=%.3f m" % (L * 1e3, 2 * L ** 2 / lam(F0)))
for nm, t in (("Uniforme", UNI), ("Hamming", HAMM), ("Blackman", BLACK)):
    w, _ = hpbw(0.0, t)
    sl, _ = sidelobe_level(0.0, t)
    neff = t.sum() ** 2 / (t ** 2).sum()
    print("%-9s HPBW(0)=%.1f deg  SLL=%.1f dB  N_eff=%.2f" % (nm, w, sl, neff))


# ================================================================= 1. BUDGET TEMPOREL
print("\n=== 1. Budget temporel ===")
T_CAP = T_BUF * 1e3                       # ms
print("capture 4096/600k = %.3f ms ; borne basse %.1f angles/s ; balayage 61 angles = %.3f s ; avec 1 tampon jete : %.1f angles/s, %.3f s"
      % (T_CAP, 1e3 / T_CAP, 61 * T_CAP / 1e3, 1e3 / (2 * T_CAP), 61 * 2 * T_CAP / 1e3))

rng = np.random.default_rng(1)
def rtt_burst(n, size):           # min 6.4 ms, moyenne 7.8 ms (exp. de moyenne 1.4 ms)
    return 6.4 + rng.exponential(1.4, (size, n))
def rtt_ping(n, size):            # statistiques du ping : min 6.4, moyenne 21.6 -> excedent exp. de moyenne 15.2
    return 6.4 + rng.exponential(15.2, (size, n))

NS = 200000
res = {}
for nm, gen in (("burst", rtt_burst), ("ping", rtt_ping)):
    seq = gen(10, NS).sum(axis=1)
    par = gen(8, NS).max(axis=1) + gen(2, NS).max(axis=1)
    res[nm] = (seq, par)
    print("%-5s sequentiel x10 : moy %.1f sigma %.1f p99 %.1f | parallele (max8+max2) : moy %.1f sigma %.1f p99 %.1f"
          % (nm, seq.mean(), seq.std(), np.percentile(seq, 99), par.mean(), par.std(), np.percentile(par, 99)))
STEER_PAR = res["burst"][1].mean()
print("pointage parallele (modele burst) = %.1f ms" % STEER_PAR)

T_PROC_MAC = 8.0
STEER_A = 100.0 - 2 * T_CAP - T_PROC_MAC     # deduit de la mesure : 100 ms par angle en tout
T_PROC_PI = 2.3                               # t_proc_ms mesure par server.py sur le Pi (mode --sim, mediane)
STEER_C = 3.6                                 # pointage SPI pyadi local sur le Pi (mesure bench_steer, CLAUDE.md)
STEER_D = 0.53                                # ram-seq local : front GPIO + gen_clk + front descendant (mesure bench_steer)
STEER_A2 = 184.0                              # pointage pyadi depuis le Mac au moment de bench_steer (mesure)
scen = [
    ("A  Mac + Wi-Fi + pyadi, série\n(10 écritures, pointage 184 ms mesuré)", STEER_A2, T_CAP, T_CAP, T_PROC_MAC),
    ("B  Mac + Wi-Fi + pyadi, série, 1er essai\n(balayage de 6,1 s mesuré : pointage déduit 78 ms)", STEER_A, T_CAP, T_CAP, T_PROC_MAC),
    ("C  Pi local, SPI pyadi\n(3,6 ms mesuré)", STEER_C, T_CAP, T_CAP, T_PROC_PI),
    ("D  Pi + séquenceur RAM\n(0,53 ms mesuré, 1 tampon écarté)", STEER_D, T_CAP, T_CAP, T_PROC_PI),
    ("D'  idem, sans tampon écarté\n(à valider)", STEER_D, 0.0, T_CAP, T_PROC_PI),
]
for s in scen:
    tot = sum(s[1:])
    print("%-34s steer %.2f drop %.2f cap %.2f proc %.2f  total sequentiel %.1f ms" % (s[0].replace("\n", " "), *s[1:], tot))
# duree par balayage de 61 angles (traitement recouvert par la capture suivante pour C, D, D')
def sweep_time(s, pipelined):
    tot = sum(s[1:])
    per = max(s[1] + s[2] + s[3], s[4]) if pipelined else tot
    return per, 61 * per / 1e3
SW = {}
SWP = {}
for key, s in (("A", scen[0]), ("B", scen[1]), ("C", scen[2]), ("D", scen[3]), ("Dp", scen[4])):
    per, tt = sweep_time(s, False)
    SW[key] = (per, tt)
    perp, ttp = sweep_time(s, True)
    SWP[key] = (perp, ttp)
    print("%-3s serie : %.1f ms/angle -> %.1f angles/s, balayage 61 angles %.2f s | avec recouvrement : %.1f ms/angle, %.1f angles/s, %.2f s"
          % (key, per, 1e3 / per, tt, perp, 1e3 / perp, ttp))

# ---- fig 01 : barres empilees
fig, ax = plt.subplots(figsize=(10, 5.4))
labels = [s[0] for s in scen][::-1]
comp = ["Pointage (écritures)", "Tampon écarté (stabilisation)", "Capture utile (4096 éch.)", "Traitement + affichage"]
left = np.zeros(len(scen))
vals = np.array([s[1:] for s in scen])[::-1]
for i in range(4):
    ax.barh(range(len(scen)), vals[:, i], left=left, color=C[i], label=comp[i], edgecolor="white")
    left += vals[:, i]
for y, tot in enumerate(left):
    ax.text(tot + 2.0, y, "%.1f ms" % tot, va="center", fontsize=9)
ax.axvline(T_CAP, color="k", ls="--", lw=1.2, label="Borne basse = 1 capture (%.2f ms)" % T_CAP)
ax.set_yticks(range(len(scen)))
ax.set_yticklabels(labels, fontsize=8.5)
ax.set_xlabel("Temps par angle, étapes en série [ms]")
ax.set_title("Budget temporel par angle : la liaison Wi-Fi domine, puis la capture")
ax.set_xlim(0, 245)
ax.legend(loc="lower right")
save(fig, "fig01_budget_temps.png")

# ---- fig 02 : gigue
fig, axs = plt.subplots(1, 2, figsize=(11, 4.2))
for ax, nm, ttl, xmax in ((axs[0], "ping", "Modèle « ping » (RTT moyen 21,6 ms)", 420),
                           (axs[1], "burst", "Modèle « rafale » (RTT moyen 7,8 ms)", 120)):
    seq, par = res[nm]
    bins = np.linspace(0, xmax, 140)
    ax.hist(seq, bins=bins, density=True, alpha=0.65, color=C[0], label="10 écritures en série (moy. %.0f, p99 %.0f ms)" % (seq.mean(), np.percentile(seq, 99)))
    ax.hist(par, bins=bins, density=True, alpha=0.65, color=C[1], label="8 phases en parallèle puis 2 verrous, max₈ + max₂ (moy. %.0f, p99 %.0f ms)" % (par.mean(), np.percentile(par, 99)))
    ax.set_xlabel("Durée du pointage [ms]")
    ax.set_ylabel("Densité de probabilité [1/ms]")
    ax.set_title(ttl)
    ax.legend(loc="upper right", fontsize=8)
fig.suptitle("Gigue Wi-Fi sur le pointage (Monte-Carlo, RTT = 6,4 ms + loi exponentielle)", y=1.02)
fig.tight_layout()
save(fig, "fig02_gigue_wifi.png")

# ---- fig 03 : duree d'un balayage
fig, ax = plt.subplots(figsize=(8.5, 4.3))
names = ["A\nMac+Wi-Fi\npyadi (auj.)", "B\nMac+Wi-Fi\npyadi (1er essai)", "C\nPi local\nSPI", "D\nPi + RAM\n(1 écarté)", "D'\nPi + RAM\n(sans écart)", "Borne\nbasse"]
tt = [SW["A"][1], SW["B"][1], SW["C"][1], SW["D"][1], SW["Dp"][1], 61 * T_CAP / 1e3]
cols = [C[3], C[3], C[1], C[2], C[2], C[7]]
b = ax.bar(range(6), tt, color=cols, edgecolor="k")
for i, v in enumerate(tt):
    ax.text(i, v * 1.12, "%.2f s\n(%.1f bal./s)" % (v, 1.0 / v), ha="center", fontsize=8.5)
ax.set_yscale("log")
ax.set_ylim(0.2, 30)
ax.set_xticks(range(6))
ax.set_xticklabels(names, fontsize=8.5)
ax.set_ylabel("Durée d'un balayage de 61 angles [s]")
ax.set_title("Durée d'un balayage de 61 angles, étapes en série (échelle log)")
save(fig, "fig03_duree_balayage.png")

# ---- fig 04 : pipeline (diagramme de Gantt), scenario D
fig, ax = plt.subplots(figsize=(11, 3.9))
lanes = ["Navigateur (SSE)", "Python : FFT + CFAR", "Pluto : capture DMA", "GPIO LDRX (impulsion)"]
t = 0.0
for k in range(4):
    col = C[k]
    ax.barh(3, 0.53, left=t, color=col, edgecolor="k", height=0.55)
    ax.barh(2, T_CAP, left=t + STEER_D, color=col, alpha=0.35, edgecolor="k", hatch="//", height=0.55)
    ax.barh(2, T_CAP, left=t + STEER_D + T_CAP, color=col, edgecolor="k", height=0.55)
    t_end = t + STEER_D + 2 * T_CAP
    ax.barh(1, T_PROC_PI, left=t_end, color=col, edgecolor="k", height=0.55)
    ax.barh(0, 0.4, left=t_end + T_PROC_PI, color=col, edgecolor="k", height=0.55)
    ax.text(t_end + T_PROC_PI / 2, 1, "%d" % k, va="center", ha="center", fontsize=9, color="white")
    ax.text(t + STEER_D + T_CAP * 1.5, 2, "angle %d" % k, ha="center", va="center", fontsize=8, color="k")
    t = t_end
ax.set_yticks(range(4))
ax.set_yticklabels(lanes)
ax.set_xlabel("Temps [ms]")
ax.set_title("Pipeline possible sur le Pi (scénario D) : hachuré = tampon écarté, plein = utile (le serveur actuel traite en série)", fontsize=10)
ax.set_xlim(0, t + 8)
save(fig, "fig04_pipeline.png")


# ================================================================= 2. TABLE RAM : QUANTIFICATION
print("\n=== 2. Quantification ===")
sig = PH_STEP / np.sqrt(12)
print("rms phase quantification = %.3f deg = %.4f rad ; gain relatif max (edge) %.1f %%"
      % (sig, np.radians(sig), 100 * 0.5 / (BLACK * GCAL).min()))
print("plancher sigma^2/N : uniforme %.1f dB ; Blackman (N_eff=%.2f) %.1f dB"
      % (10 * np.log10(np.radians(sig) ** 2 / 8), BLACK.sum() ** 2 / (BLACK ** 2).sum(),
         10 * np.log10(np.radians(sig) ** 2 * (BLACK ** 2).sum() / BLACK.sum() ** 2)))
eg = np.round(BLACK * GCAL) / GCAL
print("gains effectifs Blackman apres cal+arrondi :", np.round(eg, 2), " erreur relative %:", np.round(100 * (eg / BLACK - 1), 1))

TH0 = 23.0
rs = np.random.default_rng(7)
SIG_CAL = 5.0
perr = rs.normal(0, SIG_CAL, NEL)
gerr = rs.normal(0, 0.04, NEL)
p_id = pat_db(TH0, BLACK, quant=False)
p_q = pat_db(TH0, BLACK, quant=True)
p_qc = pat_db(TH0, BLACK, quant=True, perr=perr, gerr=gerr)
for nm, p in (("ideal", p_id), ("quantifie", p_q), ("quantifie+cal 5deg/4%", p_qc)):
    i0 = np.argmax(p)
    print("  %-22s pic a %.2f deg (%.2f dB)" % (nm, TH[i0], p[i0]))
for nm, kw in (("ideal", dict(quant=False)), ("quantifie", dict(quant=True)), ("quantifie+cal", dict(quant=True, perr=perr, gerr=gerr))):
    s, pk = sidelobe_level(TH0, BLACK, **kw)
    print("  SLL Blackman @23 deg %-14s = %.1f dB" % (nm, s))
for nm, kw in (("ideal", dict(quant=False)), ("quantifie", dict(quant=True))):
    s, pk = sidelobe_level(TH0, UNI, **kw)
    print("  SLL uniforme @23 deg %-14s = %.1f dB" % (nm, s))

fig, ax = plt.subplots(figsize=(10, 4.8))
ax.plot(TH, p_id, color=C[0], lw=1.6, label="Idéal (phases continues, gains exacts)")
ax.plot(TH, p_q, color=C[1], lw=1.2, ls="--", label="Quantifié (phase 2,8125°, gain entier) - table RAM")
ax.plot(TH, p_qc, color=C[3], lw=1.0, ls=":", label="Quantifié + résidu de calibration (5° rms, 4 % rms)")
ax.axvline(TH0, color="gray", lw=0.8)
ax.set_ylim(-70, 3)
ax.set_xlim(-90, 90)
ax.set_xlabel("Angle d'arrivée [°]")
ax.set_ylabel("Diagramme en puissance, ref. pic idéal [dB]")
ax.set_title("Faisceau pointé à 23° (taper Blackman) : la quantification ne se voit que vers -40 dB")
ax.legend(loc="upper left")
save(fig, "fig05_quantification.png")

# erreur de pointage vs angle commande + plancher
angs = np.arange(-60, 60.5, 1.0)
perr_pt = {}
for nm, t in (("Blackman", BLACK), ("Uniforme", UNI)):
    e = []
    for a in angs:
        g = np.linspace(a - 4, a + 4, 8001)
        p = pat_db(a, t, quant=True, grid=g)
        e.append(g[np.argmax(p)] - a)
    perr_pt[nm] = np.array(e)
    print("erreur de pointage %-9s : max |e| = %.3f deg (a %.0f deg), rms = %.3f deg"
          % (nm, np.abs(perr_pt[nm]).max(), angs[np.argmax(np.abs(perr_pt[nm]))], perr_pt[nm].std()))
# pointage a l'angle 23 deg
for nm, t in (("Blackman", BLACK), ("Uniforme", UNI)):
    g = np.linspace(TH0 - 4, TH0 + 4, 8001)
    p = pat_db(TH0, t, quant=True, grid=g)
    print("  pointage a 23 deg %s : %.3f deg" % (nm, g[np.argmax(p)]))

sgrid = np.logspace(-0.5, 1.5, 100)  # deg
neffB = BLACK.sum() ** 2 / (BLACK ** 2).sum()
fl_u = 10 * np.log10(np.radians(sgrid) ** 2 / 8)
fl_b = 10 * np.log10(np.radians(sgrid) ** 2 / neffB)
# verification Monte-Carlo du plancher (Blackman, sigma = 5 deg) : moyenne de |AF_err - AF_id|^2 / (sum a)^2
a0, ph0 = weights(0.0, BLACK, quant=False)
acc = []
rmc = np.random.default_rng(3)
G = np.linspace(-90, 90, 721)
af_id = af(G, F0, a0, ph0)
for _ in range(400):
    e = rmc.normal(0, 5.0, NEL)
    acc.append(np.mean(np.abs(af(G, F0, a0, ph0 + e) - af_id) ** 2))
print("verif MC (sigma=5 deg, Blackman) : plancher MC = %.1f dB ; formule sigma^2/N_eff = %.1f dB"
      % (10 * np.log10(np.mean(acc) / a0.sum() ** 2), 10 * np.log10(np.radians(5.0) ** 2 / neffB)))
sll_b_id = sidelobe_level(0.0, BLACK)[0]
for s_ in (0.81, 2, 3.5, 5, 10):
    print("  sigma=%4.2f deg : plancher uniforme %.1f dB, Blackman %.1f dB" % (s_, 10 * np.log10(np.radians(s_) ** 2 / 8), 10 * np.log10(np.radians(s_) ** 2 / neffB)))
cross = sgrid[np.argmin(np.abs(fl_b - sll_b_id))]
print("  le plancher Blackman rejoint les lobes ideaux (%.1f dB) pour sigma = %.2f deg" % (sll_b_id, cross))

fig, axs = plt.subplots(1, 2, figsize=(11.5, 4.4))
ax = axs[0]
ax.plot(angs, perr_pt["Blackman"], color=C[0], label="Blackman")
ax.plot(angs, perr_pt["Uniforme"], color=C[1], ls="--", label="Uniforme")
ax.set_xlabel("Angle commandé [°]")
ax.set_ylabel("Erreur de pointage due à la quantification [°]")
ax.set_title("(a) Erreur de pointage (sans élément ni cal.)")
ax.legend()
ax = axs[1]
ax.plot(sgrid, fl_u, color=C[1], label="Plancher $\\sigma^2/N$, uniforme")
ax.plot(sgrid, fl_b, color=C[0], label="Plancher $\\sigma^2/N_{eff}$, Blackman")
ax.axhline(sll_b_id, color=C[2], ls="--", label="Lobes idéaux Blackman (%.0f dB)" % sll_b_id)
ax.axhline(-12.8, color=C[3], ls="--", label="Lobes idéaux uniforme (-13 dB)")
ax.axvline(0.81, color="gray", ls=":", label="Quantification seule : 0,81°")
ax.set_xscale("log")
ax.set_xlabel("Erreur de phase rms par élément $\\sigma_\\varphi$ [°]")
ax.set_ylabel("Plancher de lobes secondaires [dB rel. pic]")
ax.set_title("(b) Plancher dû aux erreurs aléatoires de phase")
ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(0.01, 0.92))
fig.tight_layout()
save(fig, "fig06_pointage_plancher.png")

# ================================================================= 3. SQUINT
print("\n=== 3. Squint ===")
fs_ = np.linspace(FLO, FHI, 101)
fig, axs = plt.subplots(1, 2, figsize=(11.5, 4.4))
ax = axs[0]
for i, th in enumerate((0, 30, 60)):
    thf = np.degrees(np.arcsin(np.clip(np.sin(np.radians(th)) * F0 / fs_, -1, 1)))
    ax.plot(fs_ / 1e9, thf, color=C[i], label="commandé %d° (à 10,15 GHz)" % th)
    print("  theta0=%2d : theta(9.9)=%.2f theta(10.15)=%.2f theta(10.4)=%.2f  -> etalement %.2f deg"
          % (th, np.degrees(np.arcsin(np.sin(np.radians(th)) * F0 / FLO)), th,
             np.degrees(np.arcsin(np.sin(np.radians(th)) * F0 / FHI)),
             np.degrees(np.arcsin(np.sin(np.radians(th)) * F0 / FLO)) - np.degrees(np.arcsin(np.sin(np.radians(th)) * F0 / FHI))))
ax.set_xlabel("Fréquence RF instantanée [GHz]")
ax.set_ylabel("Direction réelle du faisceau [°]")
ax.set_title("(a) Dérive du pointage pendant la rampe")
ax.legend(fontsize=8, loc="center", bbox_to_anchor=(0.5, 0.68))
ax = axs[1]
tg = np.arange(0, 61, 2.0)
spread = np.degrees(np.arcsin(np.sin(np.radians(tg)) * F0 / FLO)) - np.degrees(np.arcsin(np.sin(np.radians(tg)) * F0 / FHI))
hb = {nm: np.array([hpbw(t_, tt_, strict=True)[0] for t_ in tg]) for nm, tt_ in (("Blackman", BLACK), ("Uniforme", UNI))}
ax.plot(tg, spread, color=C[3], lw=2, label="Étalement total sur la bande")
ax.plot(tg, hb["Blackman"], color=C[0], label="Largeur à -3 dB, Blackman")
ax.plot(tg, hb["Uniforme"], color=C[1], label="Largeur à -3 dB, uniforme")
ax.set_xlabel("Angle commandé [°]")
ax.set_ylabel("Largeur angulaire [°]")
ax.set_title("(b) Étalement dû au squint vs largeur du faisceau")
ax.legend(fontsize=8)
fig.tight_layout()
save(fig, "fig07_squint.png")
hb60 = {nm: hpbw(60.0, tt_)[0] for nm, tt_ in (("Blackman", BLACK), ("Uniforme", UNI))}
print("  HPBW a 60 deg (Blackman : 2 x demi-largeur visible) : %s ; rapport etalement/HPBW a 60 : Blackman %.2f, uniforme %.2f ; a 30 deg : %.2f / %.2f"
      % (hb60, spread[-1] / hb60["Blackman"], spread[-1] / hb60["Uniforme"], spread[15] / hb["Blackman"][15], spread[15] / hb["Uniforme"][15]))
# perte de gain / elargissement : diagramme moyenne sur la bande, phases regles a F0
for th in (0, 30, 60):
    for nm, t_ in (("Blackman", BLACK), ("Uniforme", UNI)):
        a_, ph_ = weights(th, t_, quant=False)
        g = np.linspace(th - 40, th + 40, 8001)
        g = g[(g > -89.9) & (g < 89.9)]
        pk0 = (np.abs(af(g, F0, a_, ph_)) ** 2).max()
        # gain dans la direction nominale aux bords de bande
        ed = [10 * np.log10(np.abs(af([th], f, a_, ph_))[0] ** 2 / pk0) for f in (FLO, FHI)]
        # pic de la moyenne sur la bande
        pm = np.mean([np.abs(af(g, f, a_, ph_)) ** 2 for f in np.linspace(FLO, FHI, 21)], axis=0)
        print("  %2d deg %-9s gain dans la direction nominale a 9.9 / 10.4 GHz : %.2f / %.2f dB ; pic du diagramme moyen : %.2f dB"
              % (th, nm, ed[0], ed[1], 10 * np.log10(pm.max() / pk0)))

# ================================================================= 4. FACTEUR DE RESEAU, PERTE, GRATING
print("\n=== 4. Facteur de reseau ===")
fig, axs = plt.subplots(1, 3, figsize=(13.5, 4.3), sharey=True)
for ax, th in zip(axs, (0, 30, 60)):
    for nm, t_, col, ls in (("Uniforme", UNI, C[1], "-"), ("Blackman", BLACK, C[0], "-")):
        p = pat_db(th, t_, quant=False)
        el = 10 * np.log10(np.maximum(np.cos(np.radians(TH)), 1e-6))   # facteur d'element (puissance en cos theta)
        ax.plot(TH, p + el, color=col, ls=ls, label=nm)
    ax.axvline(th, color="gray", lw=0.7)
    ax.set_ylim(-60, 3)
    ax.set_xlim(-90, 90)
    ax.set_xlabel("Angle [°]")
    ax.set_title("Pointé à %d°" % th)
    ax.legend(loc="lower left", fontsize=8)
axs[0].set_ylabel("Puissance (AF x élément cos θ), ref. pic à 0° [dB]")
fig.suptitle("Facteur de réseau pondéré par l'élément en cos θ : le faisceau s'élargit et perd du gain en s'écartant de l'axe", y=1.02)
fig.tight_layout()
save(fig, "fig08_facteur_reseau.png")
# grating lobes
for f in (FLO, F0, FHI):
    dl = d * f / c0
    print("  f=%.2f GHz d/lambda=%.3f ; limite pour 60 deg : %.3f ; lobe de reseau a u = %.3f (hors [-1,1] ssi |u|>1)"
          % (f / 1e9, dl, 1 / (1 + np.sin(np.radians(60))), np.sin(np.radians(60)) - 1 / dl))
for nm, t_ in (("Blackman", BLACK), ("Uniforme", UNI)):
    for f in (F0, FHI):
        a_, ph_ = weights(60, t_, quant=False)
        v = 10 * np.log10(np.abs(af([-90.0], f, a_, ph_))[0] ** 2 / a_.sum() ** 2)
        print("  pointe 60 deg, %s, f=%.2f GHz : AF a -90 deg = %.1f dB (avant element) ; apres element cos : -inf" % (nm, f / 1e9, v))
fig, axs = plt.subplots(1, 2, figsize=(11.5, 4.4))
tg = np.arange(0, 70.1, 2.0)
ax = axs[0]
for nm, t_, col in (("Blackman", BLACK, C[0]), ("Uniforme", UNI, C[1])):
    h = np.array([hpbw(x, t_, strict=True)[0] for x in tg])
    ax.plot(tg, h, color=col, label="%s (calcul numérique)" % nm)
    ax.plot(tg, h[0] / np.cos(np.radians(tg)), color=col, ls=":", label="%s : $\\theta_{3dB}(0)/\\cos\\theta$" % nm)
    print("  HPBW %s : 0 deg %.1f, 30 deg %.1f, 60 deg %.1f (1/cos : %.1f, %.1f)" % (nm, h[0], h[15], h[30], h[0] / np.cos(np.radians(30)), h[0] / 0.5))
ax.set_xlabel("Angle de pointage [°]")
ax.set_ylabel("Largeur à -3 dB [°]")
ax.set_title("(a) Élargissement du faisceau")
ax.legend(fontsize=8)
ax = axs[1]
ax.plot(tg, 10 * np.log10(np.cos(np.radians(tg))), color=C[2], label="Perte en cos θ (ouverture projetée)")
ax.plot(tg, 20 * np.log10(np.cos(np.radians(tg))), color=C[3], label="Perte en cos² θ (patch plus directif)")
ax.set_xlabel("Angle de pointage [°]")
ax.set_ylabel("Perte de balayage [dB]")
ax.set_title("(b) Perte de balayage (modèle)")
ax.legend(fontsize=8)
fig.tight_layout()
save(fig, "fig09_largeur_perte.png")
print("  perte a 30/60 deg : cos : %.2f / %.2f dB ; cos^2 : %.2f / %.2f dB"
      % (10 * np.log10(np.cos(np.radians(30))), 10 * np.log10(0.5), 20 * np.log10(np.cos(np.radians(30))), 20 * np.log10(0.5)))


# ================================================================= 5. FANTOMES (vue de dessus)
print("\n=== 5. Fantomes de lobes secondaires ===")
ANG = np.arange(-60, 60.1, 2.0)             # 61 angles
RB = np.arange(0.5, 12.0, 0.05)
N_REF, PFA = 32, 1e-4
ALPHA = N_REF * (PFA ** (-1.0 / N_REF) - 1)
print("alpha(N=32, Pfa=1e-4) = %.2f = %.2f dB" % (ALPHA, 10 * np.log10(ALPHA)))
TG = [dict(R=3.0, th=-25.0, snr=50.0, nm="réflecteur fort"), dict(R=5.0, th=20.0, snr=22.0, nm="personne")]
rg = np.random.default_rng(11)
perr_f = rg.normal(0, 3.5, NEL)             # erreurs de calibration residuelles, FIXES (par element)
gerr_f = rg.normal(0, 0.03, NEL)
noise = rg.exponential(1.0, (len(ANG), len(RB)))

def simulate(taper):
    det = {}
    P = noise.copy()
    for i, a in enumerate(ANG):
        w_a, w_ph = weights(a, taper, quant=True, perr=perr_f, gerr=gerr_f)
        for tg in TG:
            g = np.abs(af([tg["th"]], F0, w_a, w_ph))[0] ** 2 / w_a.sum() ** 2   # puissance relative (pic = 1)
            resp = np.exp(-4 * np.log(2) * ((RB - tg["R"]) / 0.3) ** 2)
            P[i] += 10 ** (tg["snr"] / 10) * g * resp
    thr = ALPHA * 1.0
    out = []
    for i, a in enumerate(ANG):
        above = (P[i] > thr) & (RB >= 0.8)
        if not above.any():
            continue
        # pic de chaque paquet contigu au-dessus du seuil (comme find_targets : un point par cible), puis le plus proche
        edges = np.flatnonzero(np.diff(np.concatenate([[0], above.astype(int), [0]])))
        peaks = [s + np.argmax(P[i][s:e]) for s, e in zip(edges[0::2], edges[1::2])]
        out.append((a, RB[min(peaks)]))
    return out, P

def classify(a, R):
    s, p = TG
    if abs(R - s["R"]) < 0.4:
        return "main" if abs(a - s["th"]) < 12 else "ghost"
    if abs(R - p["R"]) < 0.4 and abs(a - p["th"]) < 12:
        return "person"
    return "other"

fig = plt.figure(figsize=(11, 3.9))
stats = {}
for k, (nm, tp) in enumerate((("Uniforme", UNI), ("Blackman", BLACK))):
    out, P = simulate(tp)
    ax = fig.add_subplot(1, 2, k + 1)
    cls = {"main": [], "ghost": [], "person": [], "other": []}
    for a, R in out:
        cls[classify(a, R)].append((a, R))
    spec = (("main", C[0], "o", "Réflecteur fort (vrai)"), ("ghost", C[3], "o", "Arc : lobes secondaires et flancs"),
            ("person", C[2], "o", "Personne détectée"), ("other", C[7], "x", "Autre détection"))
    for key, col, mk, lab in spec:
        if cls[key]:
            xs = [R * np.sin(np.radians(a)) for a, R in cls[key]]
            ys = [R * np.cos(np.radians(a)) for a, R in cls[key]]
            ax.scatter(xs, ys, s=22, color=col, marker=mk, label="%s (%d)" % (lab, len(cls[key])))
    for tg in TG:
        ax.plot(tg["R"] * np.sin(np.radians(tg["th"])), tg["R"] * np.cos(np.radians(tg["th"])), marker="*", ms=14, mfc="none", mec="k", ls="none")
    ax.set_aspect("equal")
    ax.set_xlim(-5, 5)
    ax.set_ylim(0, 5.5)
    ax.set_xlabel("x [m]")
    ax.set_ylabel("y (distance en avant) [m]")
    ax.set_title("%s : plus proche détection par direction" % nm)
    ax.legend(fontsize=7.5, loc="upper left")
    # detection de la personne ?
    ip = np.argmin(np.abs(ANG - 20))
    near = [(a, R) for a, R in out if abs(a - 20) < 1]
    stats[nm] = (len(cls["ghost"]), near)
    print("  %-9s : %d fantomes sur %d angles, %d autres ; plus proche detection a +20 deg : %s ; personne vue : %s"
          % (nm, len(cls["ghost"]), len(ANG), len(cls["other"]), near, len(cls["person"]) > 0))
    # niveau max de lobe secondaire (hors lobe principal +-15 deg) vu du reflecteur
    lv = []
    for i, a in enumerate(ANG):
        w_a, w_ph = weights(a, tp, quant=True, perr=perr_f, gerr=gerr_f)
        g = np.abs(af([TG[0]["th"]], F0, w_a, w_ph))[0] ** 2 / w_a.sum() ** 2
        lv.append((a, 10 * np.log10(g)))
    far = [v for a, v in lv if abs(a - TG[0]["th"]) > 25]
    print("     (niveau median a 25-45 deg de l'axe : %.1f dB ; au-dela de 45 deg : %.1f dB)" % (np.median([v for a, v in lv if 25 < abs(a - TG[0]["th"]) <= 45]), np.median([v for a, v in lv if abs(a - TG[0]["th"]) > 45])))
    print("     niveau du reflecteur dans les lobes (>25 deg de l'axe) : max %.1f dB, median %.1f dB ; seuil de detection => il faut SNR_ghost > %.1f dB"
          % (max(far), np.median(far), 10 * np.log10(ALPHA)))
for nm_, tp_ in (("Uniforme", UNI), ("Blackman", BLACK)):
    w_a, w_ph = weights(20.0, tp_, quant=True, perr=perr_f, gerr=gerr_f)
    lv_f = [10 * np.log10(np.abs(af([TG[0]["th"]], fq, w_a, w_ph))[0] ** 2 / w_a.sum() ** 2) for fq in np.linspace(FLO, FHI, 11)]
    print("  faisceau a +20 deg, reflecteur a -25 deg (%s) : niveau %.1f dB a 10.15 GHz ; sur la bande 9.9-10.4 : min %.1f, max %.1f, moyenne (puissance) %.1f dB ; SNR du fantome = %.1f dB (seuil 10.3)"
          % (nm_, lv_f[5], min(lv_f), max(lv_f), 10 * np.log10(np.mean(10 ** (np.array(lv_f) / 10))), 50 + lv_f[5]))
fig.suptitle("Simulation : réflecteur fort (SNR 50 dB, 3 m, -25°) et personne (SNR 22 dB, 5 m, +20°) - CFAR idéal, Pfa = 1e-4", y=0.99)
fig.tight_layout(rect=[0, 0, 1, 0.93])
save(fig, "fig10_fantomes.png")

# ================================================================= 6. DISTANCE
print("\n=== 6. Distance ===")
S = B_CHIRP / T_RAMP
print("S = %.2e Hz/s ; 1 kHz = %.3f m ; 1 bin (%.1f Hz) = %.4f m ; 1/T = %.0f Hz = %.2f m ; c/2B = %.2f m ; f_b max (Nyquist-100k) = %.0f kHz -> %.1f m"
      % (S, 1e3 * c0 / (2 * S), FS / NFFT, FS / NFFT * c0 / (2 * S), 1 / T_RAMP, c0 / (2 * S) / T_RAMP, c0 / (2 * B_CHIRP), 200, 200e3 * c0 / (2 * S)))
rngc = np.random.default_rng(5)
n = np.arange(NFFT)
fsig = 150e3
res_db = []
for trial in range(1):
    off = 137
    t_ = (n + off) / FS
    gate = (((n + off) % 600) < 300).astype(float)             # periode 2T = 1 ms = 600 echantillons ; ouvert pendant T
    x = gate * np.exp(2j * np.pi * fsig * t_)
    win = np.hanning(NFFT)
    X = np.fft.fftshift(np.fft.fft(x * win))
    fr = np.fft.fftshift(np.fft.fftfreq(NFFT, 1 / FS))
    pw = 10 * np.log10(np.abs(X) ** 2 / (np.abs(X) ** 2).max())
for off in (0, 137, 300, 451):
    gate = (((n + off) % 600) < 300).astype(float)
    x = gate * np.exp(2j * np.pi * fsig * (n + off) / FS)
    X = np.abs(np.fft.fft(x * np.hanning(NFFT))) ** 2
    fr_ = np.fft.fftfreq(NFFT, 1 / FS)
    ib = lambda f: np.argmin(np.abs(fr_ - f))
    print("  decalage %3d ech : raie centrale %.1f dB, +1 kHz %.1f dB, +3 kHz %.1f dB (ref. max) ; max a %.2f kHz du centre"
          % (off, 10 * np.log10(X[ib(fsig)] / X.max()), 10 * np.log10(X[ib(fsig + 1e3)] / X.max()), 10 * np.log10(X[ib(fsig + 3e3)] / X.max()), (fr_[np.argmax(X)] - fsig) / 1e3))
kk = np.arange(-9, 10)
ck = 0.5 * np.sinc(kk / 2.0)
print("  raies theoriques k kHz : ", ", ".join("%d: %.1f dB" % (k, 10 * np.log10(max(abs(c_) ** 2 / 0.25, 1e-12))) for k, c_ in zip(kk, ck) if k >= 0 and abs(c_) > 1e-9))
for k in (1, 3, 5, 7, 11, 33):
    print("     k=%2d : %.1f dB a %.2f m du pic" % (k, 10 * np.log10(abs(0.5 * np.sinc(k / 2.0)) ** 2 / 0.25), k * 1e3 * c0 / (2 * S)))

fig, ax = plt.subplots(figsize=(10, 4.6))
m = np.abs(fr - fsig) < 8e3
ax.plot((fr[m] - fsig) / 1e3, pw[m], color=C[0], lw=1.2, label="Spectre simulé (4096 éch., fenêtre de Hann)")
fe = np.linspace(-8e3, 8e3, 2001)
ax.plot(fe / 1e3, 10 * np.log10(np.maximum(np.sinc(fe * T_RAMP) ** 2, 1e-9)) + 10 * np.log10(0.25 / 0.25) - 10 * np.log10(1.0) + pw[m].max(), color=C[1], ls="--", label="Enveloppe théorique $\\mathrm{sinc}^2(fT)$")
kt = kk[(np.abs(ck) > 1e-9)]
ax.plot(kt, 10 * np.log10(ck[np.abs(ck) > 1e-9] ** 2 / 0.25) + pw[m].max(), ls="none", marker="v", color=C[3], label="Raies théoriques (k impair + k = 0)")
ax.set_ylim(-70, 5)
ax.set_xlim(-8, 8)
ax.set_xlabel("Écart de fréquence de battement $\\Delta f$ [kHz]")
ax.set_ylabel("Puissance rel. [dB]")
ax.set_title("Un seul réflecteur : peigne de raies tous les 1 kHz (= 0,15 m) sous une enveloppe de largeur 1/T = 2 kHz (0,30 m)")
sec = ax.secondary_xaxis("top", functions=(lambda f: f * 0.15, lambda r: r / 0.15))
sec.set_xlabel("Écart de distance $\\Delta R$ [m]")
ax.legend(loc="lower right", fontsize=8.5)
save(fig, "fig11_peigne.png")

# champ proche
Rn = np.linspace(0.3, 3.0, 300)
dphi = 360 * L ** 2 / (8 * Rn * lam(F0))
print("  erreur de phase au bord de l'ouverture : R=0.5 m %.1f deg ; 0.8 m %.1f ; 0.9 m %.1f ; 2L^2/lambda=%.2f m -> %.1f ; 2 m %.1f deg"
      % tuple([360 * L ** 2 / (8 * 0.5 * lam(F0)), 360 * L ** 2 / (8 * 0.8 * lam(F0)), 360 * L ** 2 / (8 * 0.9 * lam(F0)), 2 * L ** 2 / lam(F0),
               360 * L ** 2 / (8 * 2 * L ** 2 / lam(F0) * lam(F0)), 360 * L ** 2 / (8 * 2.0 * lam(F0))]))
fig, ax = plt.subplots(figsize=(8.5, 4.4))
ax.plot(Rn, dphi, color=C[0], label="Erreur de phase au bord, $360\\,L^2/(8R\\lambda)$")
ax.axhline(22.5, color=C[3], ls="--", label="Critère $\\lambda/16$ = 22,5° (définit $2L^2/\\lambda$)")
ax.axvspan(0.55, 0.70, color=C[1], alpha=0.3, label="Fuite TX→RX observée (0,55-0,7 m)")
ax.axvline(0.8, color="k", ls=":", label="Portée minimale retenue : 0,8 m")
ax.set_ylim(0, 120)
ax.set_xlabel("Distance de la cible $R$ [m]")
ax.set_ylabel("Erreur de phase de front d'onde [°]")
ax.set_title("Champ proche : au-dessous de 0,85 m, le faisceau n'est plus focalisé")
ax.legend(fontsize=8.5)
save(fig, "fig12_champ_proche.png")

# ================================================================= 7. CFAR
print("\n=== 7. CFAR ===")
for pf in (1e-2, 1e-3, 1e-4, 1e-6):
    print("  N=32 Pfa=%.0e : alpha=%.2f (%.1f dB)" % (pf, N_REF * (pf ** (-1.0 / N_REF) - 1), 10 * np.log10(N_REF * (pf ** (-1.0 / N_REF) - 1))))
for N in (8, 16, 32, 64, 21):
    a_ = N * (1e-4 ** (-1.0 / N) - 1)
    print("  Pfa=1e-4 N=%d : alpha=%.2f (%.1f dB)" % (N, a_, 10 * np.log10(a_)))
bias = np.linspace(-3, 10, 261)
fig, ax = plt.subplots(figsize=(8.5, 4.8))
for i, pf in enumerate((1e-2, 1e-3, 1e-4, 1e-6)):
    al = N_REF * (pf ** (-1.0 / N_REF) - 1)
    g = 10 ** (bias / 10)
    pe = (1 + al / (N_REF * g)) ** (-N_REF)
    ax.semilogy(bias, pe, color=C[i], label="$P_{fa}$ nominale = %.0e" % pf)
    for bdb in (3, 6):
        pe_ = (1 + al / (N_REF * 10 ** (bdb / 10))) ** (-N_REF)
        print("     Pfa nominale %.0e, biais +%d dB -> Pfa reelle %.2e (x%.0f)" % (pf, bdb, pe_, pe_ / pf))
ax.axvline(0, color="gray", lw=0.8)
ax.set_ylim(1e-7, 1)
ax.set_xlabel("Biais : bruit réel au-dessus du bruit estimé par les cellules de référence [dB]")
ax.set_ylabel("Probabilité de fausse alarme réelle")
ax.set_title("CA-CFAR (N = 32 cellules) : quelques dB de biais ruinent la $P_{fa}$")
ax.legend()
save(fig, "fig13_cfar.png")
nb_bins = int((20 - 0.8) / (FS / NFFT * c0 / (2 * S)))
print("  bins entre 0.8 et 20 m : %d ; cellules independantes (0.3 m) : %d ; angles 61" % (nb_bins, int((20 - 0.8) / 0.3)))
for pf in (1e-2, 1e-3, 1e-4, 1e-5, 1e-6):
    print("  Pfa %.0e : fausses alarmes/balayage : %.2f (bins correles) ; %.2f (cellules independantes)" % (pf, pf * nb_bins * 61, pf * int((20 - 0.8) / 0.3) * 61))

# ================================================================= 8-9. CHARGE, VITESSE
print("\n=== 8-9. Charge et scene statique ===")
print("SSE : 275 flottants x 4 o = %d o/pas ; JSON ~ %d o/pas ; a 73 pas/s : %.0f / %.0f ko/s ; a 143 pas/s : %.0f / %.0f ko/s ; en Mbit/s JSON : %.1f / %.1f"
      % (275 * 4, 275 * 9, 275 * 4 * 73 / 1e3, 275 * 9 * 73 / 1e3, 275 * 4 * 143 / 1e3, 275 * 9 * 143 / 1e3, 275 * 9 * 73 * 8 / 1e6, 275 * 9 * 143 * 8 / 1e6))
print("USB : 2 voies x 600 kS/s x 2 x 2 o (I,Q int16) = %.1f Mo/s (hypothese I/Q int16 : 4 o/echantillon-voie = 4.8 Mo/s)" % (2 * 600e3 * 4 / 1e6))
hb22 = np.radians(22.0)
for key, tt_ in (("A", SW["A"][1]), ("B", SW["B"][1]), ("C", SW["C"][1]), ("D", SW["D"][1]), ("D+recouv.", SWP["D"][1]), ("Dp", SW["Dp"][1])):
    print("  %-2s T_balayage=%.2f s : v_tangentielle max a 3 m = %.2f m/s ; a 5 m = %.2f m/s ; v radiale max (0.3 m / T) = %.2f m/s"
          % (key, tt_, hb22 * 3 / tt_, hb22 * 5 / tt_, 0.3 / tt_))
print("Doppler : 1 m/s -> 2v/lambda = %.0f Hz (bin = %.0f Hz) ; couplage distance-Doppler = %.4f m" % (2 / lam(F0), FS / NFFT, 2 / lam(F0) * c0 / (2 * S)))
print("charge : traitement 3 ms / 6.83 ms = %.0f %% a 143 pas/s ; 3 / 13.65 = %.0f %% a 73 pas/s" % (100 * 3 / 6.83, 100 * 3 / 13.65))
print("OK")
