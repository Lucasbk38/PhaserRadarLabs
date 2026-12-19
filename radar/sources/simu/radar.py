"""Radar model of the simulator: from a Scene to the raw IQ buffers the Pluto would return.

Same interface as the hardware (FakePhaser + SceneSDR inside a sources.phaser.Radar), so server.Scanner runs
unchanged. Physics:
- triangular FMCW, not synchronised with the captures: a scatterer at R gives tone +/- fb on the up / down
  ramps (phase = 2 pi fb G(t), G = integral of the ramp sign), plus its carrier phase -4 pi R / lambda
  (static scene = stable phases; a mover = Doppler, also during the capture);
- two-way amplitude sqrt(rcs) / R^2, TX horn pattern (Gaussian, az / el) and match (S11 curve of the horn),
  patch element pattern, 8-element array with the real phase quantisation, two Pluto channels
  (elements 0-3 and 4-7), small residual gain / phase errors;
- TX -> RX leakage (absolute level, depends a bit on the beam), thermal noise, RX / TX gains,
  12-bit ADC (rounding + clipping), anti-alias roll-off near Nyquist.
Absolute levels: noise at NOISE_DBFS_30 per bin (measured, CLAUDE.md section 5) and the signal set by
radar.snr_ref_db = peak-bin SNR of 1 m^2 at 10 m on boresight (n = 4096, RX 30 dB, uniform, perfect match).
That single number is the uncertain one: compare settings at a fixed snr_ref_db, and read results as
"dB of margin" (a factor 10^(dB/40) on the range).

Static clutter is fast: G(t) only takes 301 values (the ramp is 300 samples long), so the sum over thousands
of scatterers is a (301 x K) matrix product per capture.
"""

from __future__ import annotations

import collections
import os
import sys
import time
from typing import Any

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from sources import phaser as m  # noqa: E402

from .scene import Scene  # noqa: E402

PHASE_STEP = 2.8125
RX_OVERHEAD_S = 0.008   # per rx() on top of the acquisition (measured: 14.7 ms per rx for 6.8 ms of samples)
NOISE_DBFS_30 = -103.0  # per-bin noise of the sum channel, RX 30 dB, 4096 samples, Blackman window
REF_GAIN_DB = 30.0
DEFAULT_S11 = [[9.0, -4], [9.5, -6], [9.8, -10], [10.0, -16], [10.1, -25], [10.25, -12], [10.4, -7],
               [10.6, -5], [11.0, -4.5]]  # horn match read on the datasheet curve (GHz, dB), rough


class SimClock:
    """Scene time (s). Advanced by the simulated SDR; server.time.monotonic points here in the bench."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t


class FakePhaser:
    def __init__(self) -> None:
        self.gain = np.ones(8) * 127
        self.phase = 0.0
        self.pcal = [0.0] * 8
        self.gcal = [1.0] * 8
        self.freq_dev_range = 0
        self.enable = 0
        self.version = 0  # beam changes

    def set_chan_gain(self, ch: int, g: float, apply_cal: bool = True) -> None:
        self.gain[ch] = g

    def set_beam_phase_diff(self, p: float) -> None:
        self.phase = p
        self.version += 1


class SceneSDR:
    def __init__(self, radar: m.Radar, scene: Scene, clock: SimClock, realtime: bool = False, seed: int = 2):
        self.r, self.scene, self.clock, self.realtime = radar, scene, clock, realtime
        rc = scene.cfg.get("radar", {})
        self.snr_ref_db = float(rc.get("snr_ref_db", 35.0))
        horn = rc.get("horn", {})
        self.hp_az = float(horn.get("hpbw_az_deg", 40.0))
        self.hp_el = float(horn.get("hpbw_el_deg", 40.0))
        self.tilt = float(rc.get("tilt_el_deg", 0.0))
        s11 = np.asarray(horn.get("s11", DEFAULT_S11), float)
        self.s11_f, self.s11_db = s11[:, 0] * 1e9, s11[:, 1]
        self.leak_counts = 2**11 * 10 ** (float(rc.get("leak_dbfs_30", -16.0)) / 20)
        self.leak_r = float(rc.get("leak_range_m", 0.8))
        self.leak_slope = float(rc.get("leak_slope_db", 6.0))
        self.leak_ramp_jitter = np.radians(float(rc.get("leak_ramp_jitter_deg", 0.3)))  # ramp-to-ramp phase wobble
        self.n_ac = int(rc.get("wind_representatives", 200))
        self.rng = np.random.default_rng(seed)
        self.err = np.exp(1j * np.radians(self.rng.normal(0, float(rc.get("phase_err_deg", 5)), 8))) \
            * 10 ** (self.rng.normal(0, float(rc.get("gain_err_db", 0.5)), 8) / 20)
        self.leak_phase = self.rng.uniform(0, 2 * np.pi)
        self.rx_buffer_size = m.fft_size
        self.rx_hardwaregain_chan0 = self.rx_hardwaregain_chan1 = m.rx_gain_db
        self.tx_hardwaregain_chan1 = m.tx_gain_db
        self.dwells: collections.deque = collections.deque(maxlen=4000)  # [beam version, angle, t mid of last rx]
        self._E_key: Any = None
        self._E = None
        self._af_cache: dict = {}
        noise_dbfs = float(rc.get("noise_dbfs_30", NOISE_DBFS_30))
        w = np.blackman(4096)
        ratio = np.sum(w**2) / np.sum(w) ** 2
        # per-bin power of the sum channel = 2 * complex noise var * ratio / 2^22. The noise is ~0.5 LSB rms at
        # RX 30: the rounding then does not add 1/6 LSB^2 (most samples round to 0 or +-1), so no correction for it
        self.sig_a = float(np.sqrt(10 ** (noise_dbfs / 10) * 2**22 / (2 * ratio)))
        self.p_noise = 10 ** (noise_dbfs / 10)
        self.a_ref = 1.0
        self._calibrate()

    # ------------------------------------------------------------ geometry / patterns
    @property
    def lam(self) -> float:
        return m.C / (m.output_freq + self.r.bw / 2 - m.center_freq)

    def _match(self) -> float:
        f = m.output_freq + self.r.bw / 2 - m.center_freq
        g = 10 ** (np.interp(f, self.s11_f, self.s11_db) / 20)
        return float(np.sqrt(1 - g**2))

    def _pattern(self, az: Any, el: Any) -> Any:
        """Two-way amplitude pattern except the array factor: TX horn (Gaussian) x RX patch (cos^1.2 power)."""
        az, el = np.asarray(az, float), np.asarray(el, float) - self.tilt
        horn = np.exp(-2 * np.log(2) * ((az / self.hp_az) ** 2 + (el / self.hp_el) ** 2))
        patch = (np.clip(np.cos(np.radians(az)), 0, 1) * np.clip(np.cos(np.radians(el)), 0, 1)) ** 0.6
        return horn * patch

    def _weights(self) -> np.ndarray:
        ph = self.r.phaser
        steer = np.radians(np.rint(np.arange(8) * ph.phase / PHASE_STEP) * PHASE_STEP)
        return ph.gain / 127 * self.err * np.exp(-1j * steer)

    def _af(self, az: Any) -> np.ndarray:
        """(2, K): Rx1 = elements 0-3, Rx2 = 4-7, normalised so that the full uniform array on target sums to 1."""
        u = np.sin(np.radians(np.atleast_1d(az)))
        ph = np.exp(-2j * np.pi * m.ELEMENT_SPACING / self.lam * np.outer(np.arange(8), u)) * self._weights()[:, None]
        return np.stack([ph[:4].sum(0), ph[4:].sum(0)]) / 8

    def _fb(self, R: Any) -> Any:
        return 2 * (np.asarray(R) + self.r.range_offset) * self.r.slope / m.C

    def _rolloff(self, fb: Any) -> Any:
        f = np.abs(self.r.tone_freq + np.asarray(fb))
        return 1 / np.sqrt(1 + (f / (0.47 * m.sample_rate)) ** 16)

    # ------------------------------------------------------------ static clutter (matrix form)
    def _static(self, Gi_max: int) -> tuple[np.ndarray, np.ndarray] | None:
        st = self.scene.static
        if len(st.R) == 0:
            return None
        key = (self.r.slope, self.r.range_offset, self.lam, Gi_max)
        if key != self._E_key:
            fb = self._fb(st.R)
            G = np.arange(Gi_max + 1) / m.sample_rate
            self._E = np.exp(2j * np.pi * np.outer(G, fb))
            full = (np.sqrt(st.rcs) / st.R**2 * self._pattern(st.az, st.el) * self._rolloff(fb)
                    * np.exp(-4j * np.pi * st.R / self.lam))
            ac = st.ac if len(st.ac) == len(st.R) else np.zeros(len(st.R))
            self._base = full * np.sqrt(1 - ac)
            pw = np.abs(full) ** 2 * ac  # moving (wind) part: N representatives drawn by power, same total power
            self._ac_sel = None
            if pw.sum() > 0 and self.n_ac > 0:
                sel = self.rng.choice(len(pw), self.n_ac, p=pw / pw.sum())
                self._ac_sel = sel
                self._ac_amp = np.sqrt(pw.sum() / self.n_ac) * np.exp(1j * np.angle(full[sel]))
                self._ac_v = st.ac_v[sel]
                self._E_ac = self._E[:, sel]
            self._E_key, self._af_cache = key, {}
        ak = (round(float(self.r.phaser.phase), 6), tuple(np.asarray(self.r.phaser.gain).tolist()))
        af = self._af_cache.get(ak)
        if af is None:
            if len(self._af_cache) > 256:
                self._af_cache.clear()
            af = self._af_cache[ak] = (self._af(st.az), self._af(st.az[self._ac_sel]) if self._ac_sel is not None else None)
        c = self._base * np.exp(1j * self.rng.standard_normal(len(st.R)) * st.jitter)  # wind (between captures)
        return self._E, (af[0] * c).T, af[1]  # (G, K), (K, 2), AF of the wind representatives

    # ------------------------------------------------------------ one capture
    def _capture(self, i0: int, n: int, movers: list[dict], static: bool = True, leak: bool = True) -> np.ndarray:
        fs = m.sample_rate
        per = int(round(2 * self.r.ramp_time_s * fs))
        half = per // 2
        idx = i0 + np.arange(n)
        k = idx % per
        Gi = np.where(k <= half, k, per - k)
        G = Gi / fs
        tau = (idx - i0) / fs
        sig = np.zeros((2, n), complex)
        if static:
            st = self._static(half)
            if st is not None:
                E, X, af_ac = st
                sig += (E @ X)[Gi].T
                if af_ac is not None:  # wind: random radial speed per capture, phase advanced per half ramp
                    seg = (idx - i0 + (i0 % half)) // half
                    nseg = int(seg[-1]) + 1
                    t_seg = (np.arange(nseg) * half + half / 2 - (i0 % half)) / fs
                    v = self.rng.laplace(0, self._ac_v)
                    ph = np.exp(-4j * np.pi * np.outer(v, t_seg) / self.lam + 1j * self.rng.uniform(0, 2 * np.pi, len(v))[:, None])
                    for c in range(2):
                        S = self._E_ac @ ((af_ac[c] * self._ac_amp)[:, None] * ph)  # (G, nseg)
                        sig[c] += S[Gi, seg]
        for o in movers:
            fb = float(self._fb(o["R"]))
            a = (np.sqrt(o["rcs"]) / o["R"] ** 2 * float(self._pattern(o["az"], o["el"])) * float(self._rolloff(fb))
                 * self._af(o["az"])[:, 0])
            ph = 2 * np.pi * fb * G - 4 * np.pi * (o["R"] + o["vr"] * tau) / self.lam
            sig += a[:, None] * np.exp(1j * ph)[None, :]
        sig *= self.a_ref * self._match()
        if leak:
            sin_beam = float(np.clip(-self.r.phaser.phase * self.lam / (360 * m.ELEMENT_SPACING), -1, 1))
            fb = float(self._fb(self.leak_r))
            a = self.leak_counts * 10 ** (-self.leak_slope * sin_beam / 20) / 2
            seg = (idx - i0 + (i0 % half)) // half
            wob = self.rng.standard_normal(int(seg[-1]) + 1) * self.leak_ramp_jitter
            sig += a * np.exp(1j * (2 * np.pi * fb * G + self.leak_phase + wob[seg]))[None, :]
        return sig * np.exp(2j * np.pi * self.r.tone_freq * idx / fs)[None, :]

    def _calibrate(self) -> None:
        """a_ref such that 1 m^2 at 10 m on boresight gives snr_ref_db (peak bin, 4096 samples, RX 30, uniform)."""
        n, p = 4096, []
        anchor = [{"R": 10.0, "az": 0.0, "el": self.tilt, "vr": 0.0, "rcs": 1.0}]
        keep = (self.r.phaser.phase, self.r.phaser.gain.copy(), self._match)
        self.r.phaser.phase, self.r.phaser.gain[:] = 0.0, 127
        self._match = lambda: 1.0  # type: ignore[method-assign]
        self.a_ref = 1.0
        for i0 in (0, 137, 251, 419):
            x = self._capture(i0, n, anchor, static=False, leak=False)
            p.append(float(np.max(m.spectrum_magnitude([x[0], x[1]]) ** 2)))
        self.r.phaser.phase, self.r.phaser.gain[:], self._match = keep[0], keep[1], keep[2]
        self.a_ref = float(np.sqrt(10 ** (self.snr_ref_db / 10) * self.p_noise / np.mean(p)))

    # ------------------------------------------------------------ SDR interface
    def rx(self) -> list:
        t_start = time.perf_counter()
        fs, n = m.sample_rate, int(self.rx_buffer_size)
        t0 = self.clock.t
        sig = self._capture(int(round(t0 * fs)), n, self.scene.movers_at(t0))
        g = 10 ** ((self.rx_hardwaregain_chan0 - REF_GAIN_DB) / 20)
        sig *= g * 10 ** (self.tx_hardwaregain_chan1 / 20)
        sig += g * self.sig_a / np.sqrt(2) * (self.rng.standard_normal((2, n)) + 1j * self.rng.standard_normal((2, n)))
        sig = np.clip(np.rint(sig.real), -2048, 2047) + 1j * np.clip(np.rint(sig.imag), -2048, 2047)
        ph = self.r.phaser
        t_mid = t0 + n / fs / 2
        if self.dwells and self.dwells[-1][0] == ph.version:
            self.dwells[-1][2] = t_mid
        else:
            sin_beam = float(np.clip(-ph.phase * self.lam / (360 * m.ELEMENT_SPACING), -1, 1))
            self.dwells.append([ph.version, float(np.degrees(np.arcsin(sin_beam))), t_mid])
        dt = n / fs + RX_OVERHEAD_S
        self.clock.t += dt
        if self.realtime:
            time.sleep(max(0.0, dt - (time.perf_counter() - t_start)))
        return [sig[0], sig[1]]

    def rx_destroy_buffer(self) -> None:
        pass

    def tx_destroy_buffer(self) -> None:
        pass


def make_radar(scene: Scene, clock: SimClock, realtime: bool = False, seed: int = 2) -> m.Radar:
    bin_hz = m.sample_rate / m.fft_size
    radar = m.Radar(None, FakePhaser(), int(m.signal_freq / bin_hz) * bin_hz, m.ramp_time_us * 1e-6, m.default_chirp_bw)
    radar.sdr = SceneSDR(radar, scene, clock, realtime, seed)
    return radar
