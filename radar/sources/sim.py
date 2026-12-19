"""Simulated Phaser + Pluto for server.py --sim (no hardware, no Qt).

Array factor of the 8 elements with the real phase quantisation (2.8125 deg), small
random gain/phase errors, three point targets and the non-sync triangular chirp
(comb spectrum). Each rx() lasts the real capture time (n_samples / 600 kHz).

Angles use the repository convention (sources.phaser.Radar.phase_diff): angle > 0 = LEFT,
angle < 0 = right, seen from above. TARGETS are written in that convention.

The sim also has a TX -> RX leakage at LEAK_RANGE_M (below the default min range, so it is
never a detection) whose level depends on the beam angle, like on the real board: it is what
the "settle test" (POST /api/settle_test) measures. FakeSDR.stale = True makes the first
rx() after a beam change return the previous buffer (the stale-buffer case).
"""

from __future__ import annotations

import time

import numpy as np

from sources import phaser as m

TARGETS = [(1.5, 20, 300), (3.0, -25, 40), (4.5, 45, 25)]  # range m, angle deg (>0 = left), amplitude
LEAK_RANGE_M, LEAK_AMP, LEAK_SLOPE_DB = 0.6, 10.0, 12.0  # leakage: +/-12 dB at sin(angle) = +/-1, strongest to the right
_rng = np.random.default_rng(1)
_ERR = np.exp(1j * np.radians(_rng.normal(0, 5, 8))) * 10 ** (_rng.normal(0, 0.5, 8) / 20)


class FakePhaser:
    def __init__(self) -> None:
        self.gain = np.ones(8) * 127
        self.phase = 0.0
        self.pcal = [0.0] * 8
        self.gcal = [1.0] * 8
        self.freq_dev_range = 0
        self.enable = 0
        self.version = 0  # number of beam changes (FakeSDR.stale)

    def set_chan_gain(self, ch: int, g: float, apply_cal: bool = True) -> None:
        self.gain[ch] = g

    def set_beam_phase_diff(self, p: float) -> None:
        self.phase = p
        self.version += 1


class FakeSDR:
    def __init__(self, radar: m.Radar, stale: bool = False) -> None:
        self.r = radar
        self.t0 = 0.0
        self.stale = stale
        self.rx_buffer_size = m.fft_size
        self._last: list | None = None
        self._seen = 0
        self.rx_hardwaregain_chan0 = self.rx_hardwaregain_chan1 = m.rx_gain_db
        self.tx_hardwaregain_chan1 = m.tx_gain_db

    def rx_destroy_buffer(self) -> None:
        self._last = None

    def _capture(self) -> list:
        r, fs, n = self.r, m.sample_rate, int(self.rx_buffer_size)
        t = self.t0 + np.arange(n) / fs
        self.t0 += n / fs + 0.0123  # captures are not aligned to the ramps
        lam = m.C / (m.output_freq + r.bw / 2 - m.center_freq)
        el = np.arange(8)
        steer_ph = np.radians(np.round(el * r.phaser.phase / 2.8125) * 2.8125)
        w = r.phaser.gain * _ERR
        up = np.mod(t, 2 * r.ramp_time_s) < r.ramp_time_s
        sig = np.zeros(n, complex)

        def add(rng_m: float, amp: float) -> None:
            nonlocal sig
            fb = 2 * (rng_m + r.range_offset) * r.slope / m.C
            f = r.tone_freq + np.where(up, fb, -fb)
            sig += amp * np.exp(2j * np.pi * np.cumsum(f) / fs + 1j * _rng.uniform(0, 2 * np.pi))

        for rng_m, ang, amp in TARGETS:
            # minus sign: angle > 0 = left, and Radar.phase_diff is negative for a beam to the left
            af = np.sum(w * np.exp(1j * (-2 * np.pi * m.ELEMENT_SPACING * el * np.sin(np.radians(ang)) / lam - steer_ph))) / 127 / 8
            add(rng_m, amp * af)
        sin_beam = -r.phaser.phase * lam / (360 * m.ELEMENT_SPACING)  # sine of the angle the beam points to
        add(LEAK_RANGE_M, LEAK_AMP * 10 ** (-LEAK_SLOPE_DB * float(np.clip(sin_beam, -1, 1)) / 20))
        sig *= 10 ** (self.tx_hardwaregain_chan1 / 20)
        sig += _rng.standard_normal(n) + 1j * _rng.standard_normal(n)
        sig *= 10 ** ((self.rx_hardwaregain_chan0 - m.rx_gain_db) / 20)
        sig = sig / 2
        sig = np.clip(np.real(sig), -2048, 2047) + 1j * np.clip(np.imag(sig), -2048, 2047)  # 12-bit ADC
        return [sig, sig]

    def rx(self) -> list:
        t_start = time.perf_counter()
        data = self._capture()
        out = data
        if self.stale and self._last is not None and self.r.phaser.version != self._seen:
            out = self._last  # first buffer after a beam change: captured before the change
        self._seen = self.r.phaser.version
        self._last = data
        # the real capture lasts n / fs whatever the time spent generating the signal here
        time.sleep(max(0.0, int(self.rx_buffer_size) / m.sample_rate - (time.perf_counter() - t_start)))
        return out

    def tx_destroy_buffer(self) -> None:
        pass


def make_sim_radar(stale: bool = False) -> m.Radar:
    bin_hz = m.sample_rate / m.fft_size
    radar = m.Radar(None, FakePhaser(), int(m.signal_freq / bin_hz) * bin_hz, m.ramp_time_us * 1e-6, m.default_chirp_bw)
    radar.sdr = FakeSDR(radar, stale)
    return radar
