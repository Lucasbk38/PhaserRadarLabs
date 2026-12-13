#!/usr/bin/env python3
"""Synthetic tests of the end-of-sweep step of web_scan/server.py (no hardware, no --sim).
Run: mamba run -n phaser python t_fin.py   (or python3 with adi importable)"""
import os
import sys, threading, json, time, warnings
from types import SimpleNamespace
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import server as S
import fmcw_core as core

OK = []
def check(name, cond, info=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + info) if info else ""))
    OK.append(bool(cond))

ANG = np.arange(-60, 60.01, 2.0)
def settings(**kw):
    s = dict(S.DEFAULTS); s.update(taper="Uniforme", fin_balayage=True, avg_reads=4, cfar_bias=7.0, cfar_guard=16,
                                    cfar_ref=45, cfar_smooth=31, max_range=15.0, min_range=0.8)
    s.update(kw); return s

# ------------------------------------------------------------------ 1. theoretical pattern
pat = S.fb_pattern_for(settings(), ANG)
print("d/lambda =", core.ELEMENT_SPACING * (core.output_freq + 250e6 - core.center_freq) / core.C)
print("zeros", np.round(pat.zeros, 3).tolist())
print("lobes u", np.round(pat.lobes_u, 3).tolist(), "dB", np.round(pat.lobes_db, 1).tolist())
check("uniform first zero 0.264 +-0.005", abs(pat.zero1 - 0.264) <= 0.005, f"{pat.zero1:.4f}")
exp = [-12.8, -16.4, -17.9]
for k, e in enumerate(exp):
    tol = 0.3
    check(f"uniform lobe {k+1} {e} dB", abs(pat.lobes_db[k] - e) <= tol, f"{pat.lobes_db[k]:.2f} at du={pat.lobes_u[k]:.3f}")
print("number of lobes in the scan range:", len(pat.lobes_u))
for tp in ("Hamming", "Blackman"):
    p2 = S.fb_pattern_for(settings(taper=tp), ANG)
    print(tp, "zero1", round(p2.zero1, 3), "lobes", np.round(p2.lobes_db[:4], 1).tolist())

# ------------------------------------------------------------------ 2. synthetic radar scene through the real data path
N = 4096
RAD = SimpleNamespace(tone_freq=int(100e3 / (600e3 / N)) * (600e3 / N), ramp_time_s=500e-6, bw=500e6)
SLOPE = RAD.bw / RAD.ramp_time_s
OFFS = core.cable_length / (2 * core.cable_vf)
def to_range(f): return (f - RAD.tone_freq) * core.C / (2 * SLOPE) - OFFS
def f_of(r): return RAD.tone_freq + (r + OFFS) * 2 * SLOPE / core.C
FREQ = np.fft.fftshift(np.fft.fftfreq(N, 1 / 600e3))
RNG = to_range(FREQ)
F_MAX = f_of(15.0)
BINS = np.flatnonzero((FREQ > RAD.tone_freq) & (FREQ <= F_MAX) & (RNG >= 0))
GRID = SimpleNamespace(angles=ANG, n_samples=N, freq=FREQ, bins=BINS, ranges=RNG[BINS], bin_range=RNG,
                       f_search=f_of(16.0))
def comb(r):
    """Unit-peak spectrum shape of one target: comb lines every 1 kHz under a smooth envelope."""
    f0 = f_of(r); s = np.zeros(N)
    for k in range(-3, 4):
        s += np.exp(-k * k / (2 * 1.2**2)) * np.exp(-((FREQ - (f0 + 1000 * k)) / 220.0) ** 2)
    return s / s.max()

def make_scanner():
    sc = S.Scanner.__new__(S.Scanner)
    sc.fb_lock = threading.Lock(); sc.fb = None; sc.fb_track = None; sc.fb_epoch = 0
    return sc

def scene_cycle(sc, pat_s, targets, rng, snr_db=30.0, fluct_db=1.0, n_reads=4, cyc=1, gen=1, visited=None, burst=0.0,
                keep=None):
    """targets: [(r, angle, rel_db)]. Field amplitude at beam theta_s = amp * |AF(sin ts - sin tt)| (coherent sum of
    the targets with a random phase per read), complex noise, then the true smoothing / CFAR / find_targets."""
    s = pat_s
    noise_pow = 1e-10
    shapes = [comb(r) for r, _, _ in targets]
    taper = [c / 127 for c in S.TAPERS[s["taper"]]]
    dl = core.ELEMENT_SPACING * (core.output_freq + 250e6 - core.center_freq) / core.C
    guard, ref, sm = sc_bins(s)
    vis = range(len(ANG)) if visited is None else visited
    seen = []
    for i in vis:
        each = []
        for k in range(n_reads):
            sig = np.zeros(N, complex)
            for (r, a, rel), sh in zip(targets, shapes):
                af = abs(S.array_response(np.sin(np.radians(ANG[i])) - np.sin(np.radians(a)), taper, dl)[0])
                g = fluct_db * rng.standard_normal()
                if burst and rng.random() < burst:
                    g += rng.uniform(3, 8)
                amp = np.sqrt(noise_pow) * 10 ** ((snr_db + rel + g) / 20) * af
                sig = sig + amp * sh * np.exp(2j * np.pi * rng.random())
            nz = np.sqrt(noise_pow / 2) * (rng.standard_normal(N) + 1j * rng.standard_normal(N))
            each.append(np.abs(sig + nz))
        mag = sum(each) / len(each)
        power = mag ** 2
        power = np.convolve(power, np.ones(sm) / sm, mode="same")
        thr = core.ca_cfar(power, guard, ref, s["cfar_bias"], False)
        tg = core.find_targets(FREQ, power, thr, (RAD.tone_freq, GRID.f_search), 1 / RAD.ramp_time_s, to_range, limit=64)
        tg = [t for t in tg if s["min_range"] <= t.range_m <= s["max_range"]]
        rec = S.fb_make_record(each, None, GRID, tg, thr / 10 ** (s["cfar_bias"] / 10), 0.0)
        sc._fin_store({"grid": GRID, "i": i, "gen": gen, "cyc": cyc}, rec)
        seen.append((i, rec["dets"]))
    return seen

def sc_bins(s):
    k = N / 4096
    return int(round(s["cfar_guard"] * k)), int(round(s["cfar_ref"] * k)), int(round(s["cfar_smooth"] * k))

def report_unmarked(sc, ev, pat_s, label):
    """For each detection that is neither the source's beam nor a ghost: du, zone, margin to the bound."""
    b = sc._last
    out = []
    srcs = ev["sources"]
    for k, s_ in enumerate(srcs):
        ut = np.sin(np.radians(s_["a_fin"]))
        for i in np.flatnonzero(b["vis"]):
            if not b["dets"][i]:
                continue
            a = float(ANG[i])
            isg = any(abs(g["a"] - a) < 1e-6 and g["source_idx"] == k for g in ev["fantomes"])
            if abs(a - s_["a_faisceau"]) < 1e-6 or isg:
                continue
            du = np.sin(np.radians(a)) - ut
            z, lvl = S.fb_zone(pat_s, du, 0.07)
            out.append((a, round(du, 3), z))
    print(label, "unmarked detections (angle, du, zone):", out)
    return out

def invariants(sc, ev, label):
    """Each beam appears once among sources + ghosts of a range group; sources never share a beam in a group."""
    bad = []
    for k, s_ in enumerate(ev["sources"]):
        for k2 in range(k):
            o = ev["sources"][k2]
            if abs(o["r"] - s_["r"]) <= 0.3 and abs(o["a_faisceau"] - s_["a_faisceau"]) < 1e-6:
                bad.append(("same source beam", k2, k, s_["a_faisceau"]))
        if any(abs(g["a"] - s_["a_faisceau"]) < 1e-6 and abs(g["r"] - s_["r"]) <= 0.3 for g in ev["fantomes"]):
            bad.append(("source beam also a ghost", k, s_["a_faisceau"]))
    seen = {}
    for g in ev["fantomes"]:
        key = (round(g["a"], 2), round(g["r"], 1))
        if key in seen and seen[key] != g["source_idx"]:
            bad.append(("ghost of two sources", key))
        seen[key] = g["source_idx"]
    check(label + " invariants (one beam = one role)", not bad, str(bad[:4]))

def run(sc, s, targets, seed, **kw):
    rng = np.random.default_rng(seed)
    pat_s = S.fb_pattern_for(s, ANG)
    scene_cycle(sc, s, targets, rng, **kw)
    sc._last = sc.fb
    ev = sc._fin_cycle(s, kw.get("cyc", 1), kw.get("gen", 1))
    invariants(sc, ev, "run")
    return ev, pat_s

# 2a. one reflector at 20 deg
sc = make_scanner()
s = settings()
t0 = time.perf_counter()
ev, pat_s = run(sc, s, [(5.0, 20.0, 0.0)], 1, snr_db=30.0)
dt = time.perf_counter() - t0
nd = int(np.sum([len(d) > 0 for d in sc._last["dets"]]))
print("2a sources", ev["sources"]); print("2a ghosts", len(ev["fantomes"]), "zones", sorted({g["zone"] for g in ev["fantomes"]}), "beams with detections", nd)
check("2a one source", len(ev["sources"]) == 1, f"{len(ev['sources'])} sources")
check("2a source at 20 deg +-1", len(ev["sources"]) >= 1 and abs(ev["sources"][0]["a_fin"] - 20) < 1.0,
      f"a_fin={ev['sources'][0]['a_fin'] if ev['sources'] else None}")
check("2a all other detections are ghosts", len(ev["fantomes"]) == nd - 1, f"ghosts {len(ev['fantomes'])} of {nd - 1}")
un = report_unmarked(sc, ev, pat_s, "2a(fb_win 0.07)")
print("2a  full cycle time incl. synthetic generation: %.2f s" % dt)
# same at several win values: marks again from the same detections
for win in (0.10, 0.13):
    sc2 = make_scanner(); s2 = settings(fb_win=win)
    ev2, pat2 = run(sc2, s2, [(5.0, 20.0, 0.0)], 1, snr_db=30.0)
    nd2 = int(np.sum([len(d) > 0 for d in sc2._last["dets"]]))
    print(f"2a fb_win={win}: sources {len(ev2['sources'])}, ghosts {len(ev2['fantomes'])}/{nd2-1}")
    report_unmarked(sc2, ev2, pat2, f"2a(fb_win {win})")

# 2a'. SNR 22 / 30 / 40, angles -50, 0, 45, fb_win 0.07 / 0.13 / 0.2
for win in (0.07, 0.13, 0.2):
  for snr in (22.0, 30.0, 40.0):
    tot_s = tot_u = 0
    for ang in (-50.0, 0.0, 20.0, 45.0):
        sc3 = make_scanner()
        ev3, _ = run(sc3, settings(fb_win=win), [(5.0, ang, 0.0)], 5, snr_db=snr)
        nd3 = int(np.sum([len(d) > 0 for d in sc3._last["dets"]]))
        tot_s += len(ev3["sources"]); tot_u += nd3 - 1 - len(ev3["fantomes"])
        if len(ev3["sources"]) > 1 and win == 0.07:
            print("      angle", ang, "snr", snr, "sources (r, a_fin, a_beam, fiable):", [(x["r"], x["a_fin"], x["a_faisceau"], x["fiable"]) for x in ev3["sources"]])
    print(f"2a' fb_win {win} snr {snr}: 4 single-reflector scenes -> {tot_s} sources (4 expected), {tot_u} detections left unmarked")

# 2b. two reflectors, same range, -30 and +25 (sin sum = 0.923 = lobe-3 peak): comparable amplitudes
sc = make_scanner()
ev, pat_s = run(sc, s, [(5.0, -30.0, 0.0), (5.0, 25.0, -1.0)], 2, snr_db=30.0)
print("2b sources", [(x["r"], x["a_fin"], x["db"]) for x in ev["sources"]], "ghosts", len(ev["fantomes"]))
check("2b two sources", len(ev["sources"]) == 2, f"{len(ev['sources'])}")
if len(ev["sources"]) == 2:
    angs = sorted(x["a_fin"] for x in ev["sources"])
    check("2b angles ~ -30 / +25 (+-1.5)", abs(angs[0] + 30) < 1.5 and abs(angs[1] - 25) < 1.5, str(angs))
report_unmarked(sc, ev, pat_s, "2b")
# weaker second source (10.9 dB under is the limit): -8 dB stays a source, -14 is a ghost of the first
for rel in (-8.0, -14.0):
    sc = make_scanner()
    ev, _ = run(sc, s, [(5.0, -30.0, 0.0), (5.0, 25.0, rel)], 3, snr_db=35.0)
    print(f"2b' second source at {rel} dB: sources (r, a_fin, a_beam, db, fiable) {[(x['r'], x['a_fin'], x['a_faisceau'], x['db'], x['fiable']) for x in ev['sources']]}")

# 2c. aim-like partial cycle: only the angles of a band are visited
sc = make_scanner()
band = [i for i in range(len(ANG)) if abs(ANG[i] - 20) <= 10]
ev, _ = run(sc, s, [(5.0, 20.0, 0.0)], 4, snr_db=30.0, visited=band)
check("2c partial cycle: n_angles = visited", ev["n_angles"] == len(band), f"{ev['n_angles']} vs {len(band)}")
print("2c source:", ev["sources"])
check("2c partial cycle: one source within 2.5 deg of 20 (spec guard 1 step: may fall back on the strongest beam)", len(ev["sources"]) == 1 and abs(ev["sources"][0]["a_fin"] - 20) < 2.5)

# ------------------------------------------------------------------ 3. fine angle with direct energies
def cs_from_levels(levels_db, hw_bins=1):
    """levels_db: (NA, K) -> cs with the energy of every read in one bin (bin 20 of 41)."""
    NA, K = levels_db.shape
    cs = np.zeros((NA, K, 42)); p = 10 ** (levels_db / 10)
    cs[:, :, 21:] = p[:, :, None]  # bins 20.. carry the energy: cs[21] - cs[20] = p
    cs[:, :, :20] = 0
    cs[:, :, 20] = 0
    return cs
def fine_trial(rng, at, K=4, burst=0.0, fl=1.0, method="1.67", amp=40.0):
    taper = [1.0] * 8; dl = 0.4736
    lv = 20 * np.log10(np.maximum(np.abs(S.array_response(np.sin(np.radians(ANG)) - np.sin(np.radians(at)), taper, dl)), 1e-6)) + amp
    L = lv[:, None] + fl * rng.standard_normal((len(ANG), K))
    if burst:
        m = rng.random(L.shape) < burst
        L = L + m * rng.uniform(3, 8, L.shape)
    dets = [[(5.0, float(lv[i]), 20, 1e-12)] if lv[i] > amp - 10 else [] for i in range(len(ANG))]
    p = settings(fb_method=method)
    pt = S.fb_pattern_for(p, ANG)
    ev, _ = S.fb_compute(ANG, np.ones(len(ANG), bool), dets, cs_from_levels(L), 1, p, pt, None, 0.0)
    return ev
rng = np.random.default_rng(10)
errs = [abs(fine_trial(rng, 21.3)["sources"][0]["a_fin"] - 21.3) for _ in range(300)]
errs_n = [abs(fine_trial(rng, 21.3, method="1.5")["sources"][0]["a_fin"] - 21.3) for _ in range(300)]
beam = [abs(fine_trial(rng, 21.3)["sources"][0]["a_faisceau"] - 21.3) for _ in range(300)]
print("3 target 21.3 / step 2 / 4 reads / 1 dB: err 1.67 mean %.2f max %.2f | 1.5 mean %.2f | strongest beam %.2f" % (np.mean(errs), np.max(errs), np.mean(errs_n), np.mean(beam)))
check("3 fine angle within 1 deg (mean)", np.mean(errs) < 1.0, "mean %.2f median %.2f" % (np.mean(errs), np.median(errs)))
check("3 fine angle median within 1 deg", np.median(errs) < 1.0)
check("3 fine angle within 1 deg (95th percentile)", np.percentile(errs, 95) < 1.0, "p95=%.2f" % np.percentile(errs, 95))
check("3 better than the strongest beam", np.mean(errs) < np.mean(beam))
# bursts
rng = np.random.default_rng(11)
eb = [abs(fine_trial(rng, 21.3, burst=0.10)["sources"][0]["a_fin"] - 21.3) for _ in range(400)]
rng = np.random.default_rng(11)
ebn = [abs(fine_trial(rng, 21.3, burst=0.10, method="1.5")["sources"][0]["a_fin"] - 21.3) for _ in range(400)]
rng = np.random.default_rng(11)
ebb = [abs(fine_trial(rng, 21.3, burst=0.10)["sources"][0]["a_faisceau"] - 21.3) for _ in range(400)]
print("3 bursts 10%%: 1.67 mean %.2f | 1.5 mean %.2f | strongest beam mean %.2f" % (np.mean(eb), np.mean(ebn), np.mean(ebb)))
check("3 bursts: 1.67 better than 1.5 on average", np.mean(eb) < np.mean(ebn), "%.2f vs %.2f" % (np.mean(eb), np.mean(ebn)))
# one read: forced 1.5
rng = np.random.default_rng(12)
ev1 = fine_trial(rng, 21.3, K=1)
check("3 one read: method forced to 1.5", ev1["methode"] == "1.5", ev1["methode"])
# edge of the scan: one-sided -> unreliable
ev_e = fine_trial(np.random.default_rng(13), 60.0)
print("3 edge 60 deg:", ev_e["sources"][0])
check("3 edge: fiable false at +60", ev_e["sources"][0]["fiable"] is False)
# no peak (flat): fall back
flat = S.fb_fine_angle(ANG, np.full(len(ANG), 10.0), None, 30, 0.26, 6.0, 2.0)
check("3 flat levels (a >= 0): beam angle kept, unreliable", flat[0] == ANG[30] and flat[1] is False, str(flat))
print("3 (info) spec guard = 1 step: mean %.2f, median %.2f, p95 %.2f" % (np.mean(errs), np.median(errs), np.percentile(errs, 95)))
S.FB_GUARD_STEPS = 2.0
rng = np.random.default_rng(10)
e2g = [abs(fine_trial(rng, 21.3)["sources"][0]["a_fin"] - 21.3) for _ in range(300)]
print("3 (info) proposed guard = 2 steps: mean %.2f, median %.2f, p95 %.2f" % (np.mean(e2g), np.median(e2g), np.percentile(e2g, 95)))
rng = np.random.default_rng(11)
e2b = [abs(fine_trial(rng, 21.3, burst=0.10)["sources"][0]["a_fin"] - 21.3) for _ in range(400)]
print("3 (info) guard 2, bursts 10%%: 1.67 mean %.2f" % np.mean(e2b))
S.FB_GUARD_STEPS = 1.0

# ------------------------------------------------------------------ 4. track gate / choice
p = settings()
pt = S.fb_pattern_for(p, ANG)
def two_src(db2, a2=-30.0):
    levels = np.full((len(ANG), 4), -20.0)
    return None
rng = np.random.default_rng(14)
# build two well separated sources at the same range 20 and -30 with levels 0 / -x dB
def build(levs):
    L = np.full((len(ANG), 4), 0.0); dets = [[] for _ in ANG]
    taper = [1.0] * 8
    tot = np.zeros(len(ANG))
    for (a, lv, r) in levs:
        tot += 10 ** ((lv + 20 * np.log10(np.maximum(np.abs(S.array_response(np.sin(np.radians(ANG)) - np.sin(np.radians(a)), taper, 0.4736)), 1e-6))) / 10)
    db = 10 * np.log10(tot) + 40
    L = db[:, None] + 0 * L
    for i in range(len(ANG)):
        if db[i] > 40 - 10:
            dets[i] = [(5.0, float(db[i]), 20, 1e-12)]
    return L, dets
L, dets = build([(20.0, 0.0, 5.0), (-30.0, -3.0, 5.0)])
tr = {"r": 5.0, "a": -30.0, "t": 0.0}
ev, tr2 = S.fb_compute(ANG, np.ones(len(ANG), bool), dets, cs_from_levels(L), 1, p, pt, tr, 1.0)
print("4 sources", [(x["a_fin"], x["db"]) for x in ev["sources"]], "choix", ev["choix"], "piste", ev["piste"])
check("4 track kept: weaker source in the gate chosen (3 dB < keep 6 dB)", ev["choix"] is not None and abs(ev["sources"][ev["choix"]]["a_fin"] + 30) < 2 and ev["piste"])
L, dets = build([(20.0, 0.0, 5.0), (-30.0, -9.0, 5.0)])
ev, _ = S.fb_compute(ANG, np.ones(len(ANG), bool), dets, cs_from_levels(L), 1, p, pt, tr, 1.0)
check("4 track lost when another source is 9 dB stronger", ev["choix"] is not None and abs(ev["sources"][ev["choix"]]["a_fin"] - 20) < 2 and not ev["piste"])
ev, _ = S.fb_compute(ANG, np.ones(len(ANG), bool), dets, cs_from_levels(L), 1, p, pt, tr, 100.0)
check("4 old track expired -> no gate", not ev["piste"])
check("4 avert None for Uniforme", ev["avert"] is None)
evb, _ = S.fb_compute(ANG, np.ones(len(ANG), bool), dets, cs_from_levels(L), 1, settings(taper="Blackman"), S.fb_pattern_for(settings(taper="Blackman"), ANG), None, 0.0)
check("4 avert set for Blackman", isinstance(evb["avert"], str) and "Blackman" in evb["avert"])
json.dumps(ev)

# ------------------------------------------------------------------ 5. buffer lifetime, settings, hub, relay
sc = make_scanner()
rec = {"cs": np.cumsum(np.ones((4, len(GRID.bins) + 1)), axis=1), "dets": []}
sc._fin_store({"grid": GRID, "i": 3, "gen": 1, "cyc": 1}, rec)
sc._fin_store({"grid": GRID, "i": 4, "gen": 1, "cyc": 1}, rec)
check("5 two angles stored", int(sc.fb["vis"].sum()) == 2)
sc._fin_store({"grid": GRID, "i": 5, "gen": 1, "cyc": 2}, rec)
check("5 new cycle resets the buffer", int(sc.fb["vis"].sum()) == 1)
sc._fin_store({"grid": GRID, "i": 6, "gen": 2, "cyc": 2}, rec)
check("5 new gen resets the buffer", int(sc.fb["vis"].sum()) == 1 and sc.fb["gen"] == 2)
check("5 take with a wrong cycle gives nothing and clears", sc._fin_take(9, 2) is None and sc.fb is None)
ev = sc._fin_cycle(settings(), 1, 1)
check("5 empty cycle -> empty event in the contract format", ev["sources"] == [] and ev["fantomes"] == [] and ev["choix"] is None and ev["piste"] is False and set(ev) == {"taper","methode","pas","n_angles","sources","fantomes","choix","piste","avert"}, str(sorted(ev)))

sc = S.Scanner.__new__(S.Scanner); sc.lock = threading.Lock(); sc.pending = {}
ok = lambda ch: sc.update(ch) is None
check("5 update accepts fin_balayage + valid fb values", ok({"fin_balayage": True, "fb_rtol": 0.5, "fb_win": 0.1, "fb_method": "1.5"}))
check("5 fb_method stays a string", sc.pending["fb_method"] == "1.5" and isinstance(sc.pending["fb_method"], str))
sc.update({"fb_method": 1.67}); check("5 fb_method 1.67 given as a number -> '1.67'", sc.pending["fb_method"] == "1.67")
for bad in ({"fb_rtol": 0.05}, {"fb_rtol": 2}, {"fb_win": 0.3}, {"fb_bound": -1}, {"fb_margin": 11}, {"fb_top": 1}, {"fb_top": 13},
            {"fb_gate_m": 0.1}, {"fb_gate_deg": 50}, {"fb_keep_db": 21}, {"fb_method": "2.0"}, {"fb_rtol": float("nan")}):
    check("5 update rejects %s" % bad, not ok(bad))
check("5 fb keys not in GRID_KEYS", not (set(S.FB_KEYS) & S.GRID_KEYS))
check("5 defaults present", all(k in S.DEFAULTS for k in S.FB_KEYS) and S.DEFAULTS["fin_balayage"] is False)

hub = S.Hub()
hub.publish("config", {"a": 1}); hub.publish("cibles", {"x": 1})
q = hub.subscribe(); msgs = []
while not q.empty(): msgs.append(q.get_nowait())
check("5 hub replays cibles", any(m.startswith("event: cibles") for m in msgs), str([m.split("\n")[0] for m in msgs]))
hub.publish("config", {"a": 2})
q = hub.subscribe(); msgs = []
while not q.empty(): msgs.append(q.get_nowait())
check("5 hub forgets cibles at a config event", not any(m.startswith("event: cibles") for m in msgs))

# relay
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
got = {}
class Cam(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); got["path"] = self.path; got["body"] = json.loads(self.rfile.read(n))
        b = json.dumps({"mode": got["body"].get("mode"), "etat": "ok"}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
cam = ThreadingHTTPServer(("127.0.0.1", 0), Cam); threading.Thread(target=cam.serve_forever, daemon=True).start()
srv = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(None, S.Hub())); threading.Thread(target=srv.serve_forever, daemon=True).start()
import http.client
def post(body):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request("POST", "/video/commande", body=json.dumps(body), headers={"Content-Type": "application/json"})
    r = c.getresponse(); d = r.read(); c.close(); return r.status, d
S.VIDEO = "http://127.0.0.1:%d" % cam.server_address[1]
st, d = post({"mode": "yolo", "elevation": 12.5})
check("5 relay POST: camera got /commande + JSON", st == 200 and got.get("path") == "/commande" and got["body"] == {"mode": "yolo", "elevation": 12.5} and json.loads(d)["mode"] == "yolo", f"{st} {got} {d}")
cam.shutdown(); cam.server_close()
t0 = time.time(); st, d = post({"mode": "radar"})
check("5 relay POST unreachable -> 502 JSON, quickly", st == 502 and json.loads(d)["ok"] is False and time.time() - t0 < 5, f"{st} {d} {time.time()-t0:.1f}s")
S.VIDEO = "off"; st, d = post({"mode": "radar"}); check("5 relay POST --video off -> 404", st == 404, str(st))
srv.shutdown(); srv.server_close()

# configs
cfg = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "configs.example.json")))["configs"]
d1, d2 = dict(cfg["drone"]), dict(cfg["drone uniforme"])
diff = {k for k in set(d1) | set(d2) if d1.get(k) != d2.get(k)}
check("5 'drone uniforme' = 'drone' except taper + fin_balayage", diff == {"taper", "fin_balayage"} and d2["taper"] == "Uniforme" and d2["fin_balayage"] is True, str(diff))
check("5 'drone' still Blackman", d1["taper"] == "Blackman" and "fin_balayage" not in d1)
sc.pending = {}
check("5 'drone uniforme' accepted by update()", sc.update({k: v for k, v in d2.items() if k in S.DEFAULTS}) is None)

# ------------------------------------------------------------------ 6. aim recentring + marker path (stub, no thread of the real scanner)
import queue
def stub():
    sc = make_scanner()
    sc.q = queue.Queue(maxsize=4); sc.proc = threading.current_thread(); sc.stop_flag = threading.Event()
    sc.hits_lock = threading.Lock(); sc.aim_hits = []; sc.aim_cycle = 1; sc.aim = None; sc.gen = 1
    sc.pub_lock = threading.Lock(); sc.hub = S.Hub(); sc.msgs = []
    sc._status = lambda msg="": sc.msgs.append(msg)
    sc.settings = settings(scan_mode="aim", aim_width=20.0, aim_persist=3)
    return sc
sc = stub()
rng = np.random.default_rng(21)
scene_cycle(sc, sc.settings, [(5.0, 20.0, 0.0), (5.0, -40.0, 4.0)], rng, snr_db=30.0, cyc=1, gen=1)
sc.aim_hits = [(1, 99.0, -40.0, 5.0, -50.0)]   # what the old rule would follow: the strongest detection (a ghost / the other source)
fb = {"s": dict(sc.settings), "cyc": 1, "cibles": None, "epoch": 0}
st = sc._aim_update(1, fb)
print("6 aim state", st, "sources", [(x["a_fin"], x["db"]) for x in fb["cibles"]["sources"]], "choix", fb["cibles"]["choix"], sc.msgs)
ch = fb["cibles"]["sources"][fb["cibles"]["choix"]]
check("6 aim recentres on the chosen source (a_fin), not on aim_hits", st["state"] == "track" and abs(st["center"] - ch["a_fin"]) < 1e-6, str(st))
check("6 aim: no second computation (cibles stored for the marker, buffer taken)", sc.fb is None and fb["cibles"] is not None)
# marker path: processing thread loop publishes sweep then cibles; reuses the precomputed result
sc.q.put({"kind": "sweep", "gen": 1, "data": {"n_angles": 61}, "fb": fb})
sc.stop_flag.set()
q = sc.hub.subscribe()
S.Scanner._proc_loop(sc)
msgs = []
while not q.empty(): msgs.append(q.get_nowait())
names = [m.split("\n")[0] for m in msgs]
check("6 marker publishes sweep then cibles", names == ["event: sweep", "event: cibles"], str(names))
ev_pub = json.loads(msgs[1].split("data: ")[1])
check("6 published cibles = the one computed in _aim_update", ev_pub["sources"] == fb["cibles"]["sources"])
# non-aim marker: computed by the processing thread from the buffer
sc = stub(); scene_cycle(sc, sc.settings, [(5.0, 20.0, 0.0)], np.random.default_rng(22), snr_db=30.0, cyc=7, gen=1)
sc.q.put({"kind": "sweep", "gen": 1, "data": {"n_angles": 61}, "fb": {"s": dict(sc.settings), "cyc": 7, "cibles": None, "epoch": 0}})
sc.q.put({"kind": "sweep", "gen": 0, "data": {}, "fb": {"s": dict(sc.settings), "cyc": 7, "cibles": None, "epoch": 0}})  # stale generation: ignored
sc.stop_flag.set(); q = sc.hub.subscribe(); S.Scanner._proc_loop(sc)
msgs = []
while not q.empty(): msgs.append(q.get_nowait())
names = [m.split("\n")[0] for m in msgs]
check("6 non-aim marker: sweep + cibles, stale generation ignored", names == ["event: sweep", "event: cibles"], str(names))
ev_pub = json.loads(msgs[1].split("data: ")[1])
check("6 non-aim marker: source at 20", len(ev_pub["sources"]) == 1 and abs(ev_pub["sources"][0]["a_fin"] - 20) < 1.5, str(ev_pub["sources"]))
# fin_balayage off: _fin_off publishes an empty cibles and clears the track
sc = stub(); sc.fb_track = {"r": 1, "a": 1, "t": 0}; q = sc.hub.subscribe(); sc._fin_off()
m = q.get_nowait(); check("6 _fin_off: empty cibles published, track cleared", m.startswith("event: cibles") and sc.fb_track is None and json.loads(m.split("data: ")[1])["sources"] == [])

print("\nTOTAL", sum(OK), "/", len(OK), "passed")
sys.exit(0 if all(OK) else 1)
