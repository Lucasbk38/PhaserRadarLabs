"""Simulated Phaser + Pluto for server.py --sim (no hardware, no Qt).

Array factor of the 8 elements with the real phase quantisation (2.8125 deg), small
random gain/phase errors, three point targets and the non-sync triangular chirp
(comb spectrum). Each rx() sleeps for the real capture time (4096 / 600 kHz).
"""

from __future__ import annotations

import time

import numpy as np

import fmcw_core as m

TARGETS = [(1.5, 20, 300), (3.0, -25, 40), (4.5, 45, 25)]  # range m, angle deg, amplitude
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

    def set_chan_gain(self, ch: int, g: float, apply_cal: bool = True) -> None:
        self.gain[ch] = g

    def set_beam_phase_diff(self, p: float) -> None:
        self.phase = p


class FakeSDR:
    def __init__(self, radar: m.Radar) -> None:
        self.r = radar
        self.t0 = 0.0
        self.rx_hardwaregain_chan0 = self.rx_hardwaregain_chan1 = m.rx_gain_db
        self.tx_hardwaregain_chan1 = m.tx_gain_db

    def rx(self) -> list:
        r, fs, n = self.r, m.sample_rate, m.fft_size
        time.sleep(n / fs)
        t = self.t0 + np.arange(n) / fs
        self.t0 += n / fs + 0.0123  # captures are not aligned to the ramps
        lam = m.C / (m.output_freq + r.bw / 2 - m.center_freq)
        el = np.arange(8)
        steer_ph = np.radians(np.round(el * r.phaser.phase / 2.8125) * 2.8125)
        w = r.phaser.gain * _ERR
        up = np.mod(t, 2 * r.ramp_time_s) < r.ramp_time_s
        sig = np.zeros(n, complex)
        for rng_m, ang, amp in TARGETS:
            af = np.sum(w * np.exp(1j * (2 * np.pi * m.ELEMENT_SPACING * el * np.sin(np.radians(ang)) / lam - steer_ph))) / 127 / 8
            fb = 2 * (rng_m + r.range_offset) * r.slope / m.C
            f = r.tone_freq + np.where(up, fb, -fb)
            sig += amp * af * np.exp(2j * np.pi * np.cumsum(f) / fs + 1j * _rng.uniform(0, 2 * np.pi))
        sig *= 10 ** (self.tx_hardwaregain_chan1 / 20)
        sig += _rng.standard_normal(n) + 1j * _rng.standard_normal(n)
        sig *= 10 ** ((self.rx_hardwaregain_chan0 - m.rx_gain_db) / 20)
        sig = sig / 2
        sig = np.clip(np.real(sig), -2048, 2047) + 1j * np.clip(np.imag(sig), -2048, 2047)  # 12-bit ADC
        return [sig, sig]

    def tx_destroy_buffer(self) -> None:
        pass


def make_sim_radar() -> m.Radar:
    bin_hz = m.sample_rate / m.fft_size
    radar = m.Radar(None, FakePhaser(), int(m.signal_freq / bin_hz) * bin_hz, m.ramp_time_us * 1e-6, m.default_chirp_bw)
    radar.sdr = FakeSDR(radar)
    return radar
