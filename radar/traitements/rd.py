"""Software chirp sync + range-Doppler + MTI, for captures NOT synchronised with the ramps.

The Phaser runs a continuous triangle (up 500 us, down 500 us) and the Pluto captures at any time. The TX -> RX
leakage is a huge, close echo: after removing the tone, its frequency is +fb on the up ramps and -fb on the
down ramps, a square wave of period 2 T. Folding its instantaneous frequency modulo 2 T gives the position of
the ramps inside the capture (sync_offset). Each ramp is then a range profile (FFT over the ramp = beat
frequency = range) and the ramps together give the Doppler (FFT across ramps). Everything that does not move
(leakage, ground, tree trunks) sits at zero Doppler and is removed (MTI = mean over the ramps subtracted).

Only the up ramps are used for now (the down ramps carry the same information mirrored: 2x more data later).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class RDParams:
    fs: float               # sample rate (Hz)
    tone: float             # transmitted tone offset (Hz)
    ramp_s: float           # duration of one ramp (s)
    slope: float            # Hz/s of the chirp
    range_offset: float     # m (cable + correction), subtracted
    nfft_r: int = 512       # range FFT (zero-padded) per ramp
    nfft_d: int = 64        # Doppler FFT across ramps
    leak_lp_hz: float = 15e3  # low-pass to isolate the leakage for the sync
    mti: str = "mean"       # "mean": subtract the mean over ramps (removes everything static); "none"
    notch_mps: float = 0.5  # radial speeds below this (m/s) also discarded after the FFT (leaves, grass). In speed,
                            # not in bins: a longer capture has finer bins, the leaves keep the same speed
    lam: float = 0.0302     # wavelength at the chirp centre (m)
    use_down: bool = True   # down ramps too (mirrored, phase-aligned): 2 kHz ramp rate, +3 dB


def baseband(x: np.ndarray, p: RDParams, i0: int = 0) -> np.ndarray:
    """Remove the tone (the beat of a target at range R is then +fb on the up ramps)."""
    n = np.arange(len(x)) + i0
    return x * np.exp(-2j * np.pi * p.tone * n / p.fs)


def sync_offset(y: np.ndarray, p: RDParams) -> tuple[int, float]:
    """Start index of the first up ramp in y, and a quality (0..1: contrast of the folded square wave)."""
    per = int(round(2 * p.ramp_s * p.fs))
    half = per // 2
    # low-pass: keep the leakage (strongest close echo), reject the far scene
    k = max(3, int(p.fs / p.leak_lp_hz))
    yl = np.convolve(y, np.ones(k) / k, mode="same")
    d = np.angle(yl[1:] * np.conj(yl[:-1]))  # instantaneous frequency (rad / sample)
    nf = (len(d) // per) * per
    fold = d[:nf].reshape(-1, per).mean(0)   # one period: +w on the up ramp, -w on the down ramp
    # the up ramp is the half period with the largest sum: circular window sum, best start
    c = np.concatenate([fold, fold])
    cs = np.concatenate([[0], np.cumsum(c)])
    win = cs[half:half + per] - cs[:per]
    start = int(np.argmax(win))
    q = float((win.max() - win.min()) / (2 * np.sum(np.abs(fold)) + 1e-12))
    return start % per, q


def range_doppler(y: np.ndarray, p: RDParams, start: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Power map (Doppler bins, range bins) of the up ramps, MTI applied. Returns (power, ranges m, doppler Hz)."""
    per = int(round(2 * p.ramp_s * p.fs))
    half = per // 2
    guard = 6  # samples skipped at each end of a ramp (turnaround transient, filter settling)
    L = half - 2 * guard
    w_r = np.hanning(L)
    f_r = np.fft.fftfreq(p.nfft_r, 1 / p.fs)
    if p.use_down:
        # every half ramp from the first up ramp: up, down, up, down... (the capture may start in a down ramp)
        first = start - half if start >= half else start
        starts = np.arange(first, len(y) - half + 1, half)
        is_up = ((starts - start) // half) % 2 == 0
        segs = np.stack([y[s + guard:s + guard + L] if up else y[s + guard:s + guard + L][::-1]
                         for s, up in zip(starts, is_up)])
        # a down ramp read backwards in time is an up ramp: same tone +fb, same phase up to 1 sample
        R = np.fft.fft(segs * w_r, p.nfft_r, axis=1)
        R[~is_up] *= np.exp(-2j * np.pi * f_r / p.fs)[None, :]
        # fine sync: a start error of d samples turns the up ramps by +2 pi f d / fs and the reversed down ramps by
        # -2 pi f d / fs. The leakage (static, strongest close echo) gives d to a fraction of a sample.
        lo = np.flatnonzero((f_r > 500) & (f_r < p.leak_lp_hz))
        if len(lo) and is_up.any() and (~is_up).any():
            kl = lo[np.argmax(np.abs(R[:, lo]).mean(0))]
            dphi = np.angle(np.sum(R[~is_up, kl]) * np.conj(np.sum(R[is_up, kl])))
            d = -dphi * p.fs / (4 * np.pi * f_r[kl])
            R[is_up] *= np.exp(-2j * np.pi * f_r * d / p.fs)[None, :]
            R[~is_up] *= np.exp(2j * np.pi * f_r * d / p.fs)[None, :]
        ramp_dt = p.ramp_s
    else:
        starts = np.arange(start, len(y) - half, per)
        ramps = np.stack([y[s + guard:s + guard + L] for s in starts])  # (n_ramps, L)
        R = np.fft.fft(ramps * w_r, p.nfft_r, axis=1)  # range: positive frequencies = targets
        ramp_dt = 2 * p.ramp_s
    P, fd = mti_rampes(R, ramp_dt, p, float(np.sum(w_r)))
    ranges = f_r * 3e8 / (2 * p.slope) - p.range_offset
    return P, ranges, fd


def mti_rampes(R: np.ndarray, ramp_dt: float, p: RDParams, w_sum: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Cœur du MTI sur une matrice de rampes déjà passées en distance (rampes x cases, complexe) : moyenne des rampes
    retirée (mti "mean"), FFT en vitesse (Hann), vitesses sous notch_mps mises à zéro. Sert au serveur (range_doppler)
    et, tel quel, aux chirps de Kraft (kraft/bis/comparaison_kraft.py). Renvoie (puissance (Doppler, cases), Hz)."""
    if p.mti == "mean":
        R = R - R.mean(0, keepdims=True)
    nr = R.shape[0]
    w_d = np.hanning(nr)[:, None]
    D = np.fft.fftshift(np.fft.fft(R * w_d, p.nfft_d, axis=0), axes=0)
    P = np.abs(D) ** 2 / (w_sum ** 2 * np.sum(w_d) ** 2)
    fd = np.fft.fftshift(np.fft.fftfreq(p.nfft_d, ramp_dt))
    if p.notch_mps > 0 and p.mti != "none":
        P[np.abs(fd) <= max(2 * p.notch_mps / p.lam, 0.5 * abs(fd[1] - fd[0])), :] = 0.0
    return P, fd


def mti_profile(x: np.ndarray, p: RDParams, i0: int = 0) -> tuple[np.ndarray, np.ndarray, dict]:
    """Range profile of moving things: max over Doppler of the MTI range-Doppler map. x: sum channel (complex)."""
    y = baseband(x, p, i0)
    start, q = sync_offset(y, p)
    P, ranges, fd = range_doppler(y, p, start)
    keep = ranges > 0
    prof = P[:, keep].max(0)
    dop = fd[P[:, keep].argmax(0)]
    return prof, ranges[keep], {"start": start, "q": q, "doppler": dop}
